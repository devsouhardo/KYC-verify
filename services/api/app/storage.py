"""Object storage: V4 signed URLs against GCS, in-memory locally. Uploads are
browser -> bucket direct; the API never proxies image bytes (pipeline doc)."""

from app.config import settings

# Deterministic object paths: retries overwrite, never duplicate.
DOC_FRONT = "doc-front.jpg"
DOC_BACK = "doc-back.jpg"


def selfie_frame(n: int) -> str:
    return f"selfie-{n:03d}.jpg"


class MemoryObjects:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def signed_put_url(self, bucket: str, path: str) -> str:
        return f"memory://{bucket}/{path}"

    def signed_get_url(self, bucket: str, path: str, ttl_s: int | None = None) -> str:
        return f"memory://{bucket}/{path}"

    def write(self, bucket: str, path: str, data: bytes, content_type: str | None = None) -> None:
        self.objects[f"{bucket}/{path}"] = data

    def read(self, bucket: str, path: str) -> bytes:
        return self.objects[f"{bucket}/{path}"]

    def exists(self, bucket: str, path: str) -> bool:
        return f"{bucket}/{path}" in self.objects

    def delete_prefix(self, bucket: str, prefix: str) -> int:
        keys = [k for k in self.objects if k.startswith(f"{bucket}/{prefix}")]
        for k in keys:
            del self.objects[k]
        return len(keys)


import os


def emulated() -> bool:
    """floci-gcp via STORAGE_EMULATOR_HOST: real GCS client code and real V4
    signed URLs, local bytes. The only difference from the cloud is the host
    the URLs point at (settings().storage_public_host) and the key they are
    signed with (_emulator_signer).

    Quick mode is NOT emulated: `objects()` hands back MemoryObjects there, so
    there is no GCS client to emulate against. Without this clause, a quick-mode
    process that merely inherited STORAGE_EMULATOR_HOST from its shell died at
    import — `MemoryObjects` has no `_client` (app/main.py's bucket seeding).
    """
    return bool(os.environ.get("STORAGE_EMULATOR_HOST")) and not settings().local


_emulator_creds = None


def _emulator_signer():
    """A key to sign emulator URLs with. floci-gcp serves V4 signed URLs but
    does not verify their signatures, so the key only has to exist — an
    ephemeral one per process beats checking a private key into the repo.

    ponytail: unverified signatures mean the local gate proves the API mints a
    real signed URL and that bytes land through it, not that GCS would accept
    that signature. Only the e2e run against the deployed API proves that.
    """
    global _emulator_creds
    if _emulator_creds is None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from google.oauth2 import service_account

        pem = (
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            .decode()
        )
        _emulator_creds = service_account.Credentials.from_service_account_info({
            # The key is generated just above, per process, for the emulator
            # only — nothing here is a stored secret, whatever the shape says
            # (trivy's secret scanner is told so in trivy-secret.yaml).
            "type": "service_account",
            "project_id": settings().project or "local",
            "private_key_id": "emulator",
            "private_key": pem,
            "client_email": "emulator@veritas.local",
            # Never fetched: these credentials only ever sign URLs, they are not
            # the client's credentials for API calls (that stays anonymous).
            "token_uri": "http://veritas.invalid/token",
        })
    return _emulator_creds


class GcsObjects:
    def __init__(self) -> None:
        from google.cloud import storage  # lazy for hermetic tests

        if emulated():
            from google.auth.credentials import AnonymousCredentials

            self._client = storage.Client(project=settings().project or "local", credentials=AnonymousCredentials())
        else:
            self._client = storage.Client(project=settings().project or None)

    def _blob(self, bucket: str, path: str):
        return self._client.bucket(bucket).blob(path)

    _signing_creds = None

    def _signing_kwargs(self) -> dict:
        """Cloud Run/GCE credentials carry an access token but no private key,
        so V4 signing must go through the IAM signBlob API (the api SA holds
        roles/iam.serviceAccountTokenCreator for exactly this). The storage
        client's own token is storage-scoped and signBlob rejects it, so mint
        a cloud-platform-scoped token separately."""
        if emulated():
            # The client's own credentials are anonymous and cannot sign, so
            # bring a key; and sign for the host the *browser* will PUT to,
            # since the API reaches the emulator over the compose network and
            # the applicant cannot.
            return {
                "credentials": _emulator_signer(),
                "api_access_endpoint": settings().storage_public_host or os.environ["STORAGE_EMULATOR_HOST"],
            }
        import google.auth
        from google.auth import compute_engine
        from google.auth.transport import requests as gauth_requests

        if not isinstance(self._client._credentials, compute_engine.Credentials):
            return {}  # key-file creds sign locally
        if self._signing_creds is None:
            self._signing_creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds = self._signing_creds
        if not creds.valid or creds.service_account_email == "default":
            creds.refresh(gauth_requests.Request())
        return {"service_account_email": creds.service_account_email, "access_token": creds.token}

    def signed_put_url(self, bucket: str, path: str) -> str:
        import datetime

        return self._blob(bucket, path).generate_signed_url(
            version="v4",
            method="PUT",
            expiration=datetime.timedelta(seconds=settings().signed_url_ttl_s),
            content_type="image/jpeg",
            headers={"x-goog-content-length-range": f"0,{settings().upload_max_bytes}"},
            **self._signing_kwargs(),
        )

    def signed_get_url(self, bucket: str, path: str, ttl_s: int | None = None) -> str:
        import datetime

        return self._blob(bucket, path).generate_signed_url(
            version="v4",
            method="GET",
            expiration=datetime.timedelta(seconds=ttl_s if ttl_s is not None else settings().signed_url_ttl_s),
            **self._signing_kwargs(),
        )

    def write(self, bucket: str, path: str, data: bytes, content_type: str | None = None) -> None:
        # Existing callers (geoip tables, document JPEGs) rely on the client's
        # own default ('text/plain') and never passed a type before this
        # param existed, so an explicit None must not become an explicit kwarg.
        kwargs = {"content_type": content_type} if content_type is not None else {}
        self._blob(bucket, path).upload_from_string(data, **kwargs)

    def read(self, bucket: str, path: str) -> bytes:
        return self._blob(bucket, path).download_as_bytes()

    def exists(self, bucket: str, path: str) -> bool:
        return self._blob(bucket, path).exists()

    def delete_prefix(self, bucket: str, prefix: str) -> int:
        blobs = list(self._client.list_blobs(bucket, prefix=prefix))
        for b in blobs:
            b.delete()
        return len(blobs)


_objects = None


def objects():
    global _objects
    if _objects is None:
        _objects = MemoryObjects() if settings().local else GcsObjects()
    return _objects
