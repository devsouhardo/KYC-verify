"""Client for the veritas-face service (portrait crop + embed, liveness +
match). Local mode returns deterministic scores so the journey and tests run
without models; the real client calls the Cloud Run service with an OIDC
identity token."""

from typing import Protocol

import httpx

from app.config import settings


class FaceClient(Protocol):
    def rectify(self, session_id: str, corners: dict) -> dict: ...
    def portrait(self, session_id: str) -> dict: ...
    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict: ...


class StubFaceClient:
    def rectify(self, session_id: str, corners: dict) -> dict:
        return {"rectified": bool(corners)}

    def portrait(self, session_id: str) -> dict:
        return {"found": True, "cached": True}

    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict:
        out = {"liveness": 0.97, "match": 0.90, "liveness_mode": "passive"}
        if challenge:
            out["liveness_mode"] = "active"
            out["challenge"] = {"ok": True, "observed": challenge.removeprefix("turn_"), "issue": None}
        return out


class HttpFaceClient:
    def _headers(self) -> dict:
        try:
            import google.auth.transport.requests
            import google.oauth2.id_token

            req = google.auth.transport.requests.Request()
            token = google.oauth2.id_token.fetch_id_token(req, settings().face_service_url)
            return {"Authorization": f"Bearer {token}"}
        except Exception:
            # No ADC (compose/dev-local): the face container has open ingress
            # locally; in the cloud Cloud Run IAM enforces the OIDC identity.
            return {}

    def rectify(self, session_id: str, corners: dict) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/rectify",
            json={"session_id": session_id, "corners": corners},
            headers=self._headers(),
            timeout=30,
        )
        r.raise_for_status()
        return r.json()

    def portrait(self, session_id: str) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/portrait",
            json={"session_id": session_id},
            headers=self._headers(),
            timeout=30,
        )
        r.raise_for_status()
        return r.json()

    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/liveness-match",
            json={"session_id": session_id, "frame_count": frame_count, "challenge_prompt": challenge},
            headers=self._headers(),
            timeout=60,
        )
        r.raise_for_status()
        return r.json()


def face_client() -> FaceClient:
    if settings().local or not settings().face_service_url:
        return StubFaceClient()
    return HttpFaceClient()
