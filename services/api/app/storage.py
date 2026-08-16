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

    def signed_get_url(self, bucket: str, path: str) -> str:
        return f"memory://{bucket}/{path}"

    def write(self, bucket: str, path: str, data: bytes) -> None:
        self.objects[f"{bucket}/{path}"] = data

    def exists(self, bucket: str, path: str) -> bool:
        return f"{bucket}/{path}" in self.objects


class GcsObjects:
    def __init__(self) -> None:
        from google.cloud import storage  # lazy for hermetic tests

        self._client = storage.Client(project=settings().project or None)

    def _blob(self, bucket: str, path: str):
        return self._client.bucket(bucket).blob(path)

    def signed_put_url(self, bucket: str, path: str) -> str:
        import datetime

        return self._blob(bucket, path).generate_signed_url(
            version="v4",
            method="PUT",
            expiration=datetime.timedelta(seconds=settings().signed_url_ttl_s),
            content_type="image/jpeg",
            headers={"x-goog-content-length-range": f"0,{settings().upload_max_bytes}"},
        )

    def signed_get_url(self, bucket: str, path: str) -> str:
        import datetime

        return self._blob(bucket, path).generate_signed_url(
            version="v4",
            method="GET",
            expiration=datetime.timedelta(seconds=settings().signed_url_ttl_s),
        )

    def write(self, bucket: str, path: str, data: bytes) -> None:
        self._blob(bucket, path).upload_from_string(data)

    def exists(self, bucket: str, path: str) -> bool:
        return self._blob(bucket, path).exists()


_objects = None


def objects():
    global _objects
    if _objects is None:
        _objects = MemoryObjects() if settings().local else GcsObjects()
    return _objects
