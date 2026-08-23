"""Client for the veritas-face service (portrait crop + embed, liveness +
match). Local mode returns deterministic scores so the journey and tests run
without models; the real client calls the Cloud Run service with an OIDC
identity token."""

from typing import Protocol

import httpx

from app.config import settings


class FaceClient(Protocol):
    def warm(self) -> None: ...
    def rectify(self, session_id: str, corners: dict) -> dict: ...
    def portrait(self, session_id: str) -> dict: ...
    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict: ...
    def tamper_signals(self, session_id: str) -> dict: ...


class StubFaceClient:
    def warm(self) -> None:
        return None

    def rectify(self, session_id: str, corners: dict) -> dict:
        return {"rectified": bool(corners)}

    def portrait(self, session_id: str) -> dict:
        return {"found": True, "cached": True, "ghost_match": 0.82, "portrait_px": 180, "low_quality": False}

    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict:
        # Deterministic embed so returning-applicant / face-reuse paths are
        # exercisable locally (every stub session is "the same face").
        out = {"liveness": 0.97, "pad_score": 0.97, "match": 0.90, "liveness_mode": "passive", "pad": "stub", "portrait_px": 180, "eligible_frames": 8, "embed": [0.1, 0.3, 0.5, 0.7]}
        if challenge:
            out["liveness_mode"] = "active"
            out["challenge"] = {"ok": True, "observed": challenge.removeprefix("turn_"), "issue": None}
        return out

    def tamper_signals(self, session_id: str) -> dict:
        return {"signals": {}, "regions": []}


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

    def warm(self) -> None:
        # Boots an instance AND loads its models; generous timeout because a
        # cold start is exactly what this call exists to absorb.
        httpx.post(f"{settings().face_service_url}/warm", headers=self._headers(), timeout=30)

    def rectify(self, session_id: str, corners: dict) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/rectify",
            json={"session_id": session_id, "corners": corners},
            headers=self._headers(),
            timeout=60,
        )
        r.raise_for_status()
        return r.json()

    def portrait(self, session_id: str) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/portrait",
            json={"session_id": session_id},
            headers=self._headers(),
            timeout=60,
        )
        r.raise_for_status()
        return r.json()

    def liveness_match(self, session_id: str, frame_count: int, challenge: str | None = None) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/liveness-match",
            json={"session_id": session_id, "frame_count": frame_count, "challenge_prompt": challenge},
            headers=self._headers(),
            # A cold face instance scoring a 20-44 frame burst takes 60-90s+;
            # this must stay under the API's Cloud Run timeout (300s). A read
            # timeout here strands the applicant in a retry loop.
            timeout=280,
        )
        r.raise_for_status()
        return r.json()

    def tamper_signals(self, session_id: str) -> dict:
        r = httpx.post(
            f"{settings().face_service_url}/tamper-signals",
            json={"session_id": session_id},
            headers=self._headers(),
            timeout=30,
        )
        r.raise_for_status()
        return r.json()


def face_client() -> FaceClient:
    if settings().local or not settings().face_service_url:
        return StubFaceClient()
    return HttpFaceClient()
