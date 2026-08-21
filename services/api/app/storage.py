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
    """fake-gcs-server via STORAGE_EMULATOR_HOST: real GCS client code, local
    bytes. Signed URLs can't be minted anonymously, so URL flows fall back to
    the local upload/media routes while reads/writes use the real client."""
    return bool(os.environ.get("STORAGE_EMULATOR_HOST"))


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
        import google.auth
        from google.auth import compute_engine
        from google.auth.transport import requests as gauth_requests

        if not isinstance(self._client._credentials, compute_engine.Credentials):
            return {}  # key-file / emulator creds sign locally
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

        if emulated():
            from urllib.parse import quote

            return f"{os.environ['STORAGE_EMULATOR_HOST']}/storage/v1/b/{bucket}/o/{quote(path, safe='')}?alt=media"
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
