"""Environment-driven settings. Wiring lives in env vars set by Terraform,
behavioral thresholds live in level config (primary store), secrets in Secret Manager
(mounted as env). VERITAS_LOCAL=1 swaps every cloud dependency for in-memory
fakes so the service and its tests run hermetically."""

import os
from functools import lru_cache

from pydantic import BaseModel


def _secret(name: str, default: str = "") -> str:
    """A Secret Manager payload arrives with whatever whitespace the version was
    created with, and each of these is either a base64url seed that will not
    decode with a trailing newline or a credential compared for emptiness.
    Whitespace-only therefore means unset — which is also how a deliberately
    switched-off environment says so, since Secret Manager refuses to store a
    genuinely empty payload.

    Only for secrets whose *value* is read. Never for one that feeds a stored
    one-way digest: see api_key_pepper."""
    return os.getenv(name, default).strip()


class Settings(BaseModel):
    local: bool = os.getenv("VERITAS_LOCAL", "0") == "1"
    project: str = os.getenv("GCP_PROJECT", "")
    region: str = os.getenv("GCP_REGION", "asia-southeast1")

    uploads_bucket: str = os.getenv("UPLOADS_BUCKET", "veritas-uploads")
    evidence_bucket: str = os.getenv("EVIDENCE_BUCKET", "veritas-evidence")
    # Emulated storage only (compose): the host the *browser* reaches the
    # emulator on. The API reaches it over the compose network, the applicant
    # does not — so a signed URL handed to the browser has to carry this one.
    # Empty in the cloud, where there is only one host and it is GCS.
    storage_public_host: str = os.getenv("STORAGE_PUBLIC_HOST", "")
    # Reference data, no applicant bytes: the geoip table and ASN sets the
    # refresh cron writes. Separate from evidence so retention rules can't
    # reach it and so it carries no PII lifecycle.
    assets_bucket: str = os.getenv("ASSETS_BUCKET", "veritas-assets")

    # Deliberately not _secret(): the pepper is an opaque hash input, not a
    # value that gets parsed, and it feeds three one-way digests — API key
    # lookup, IP pseudonyms, wallet tokens. Normalising it changes every digest
    # already stored, which reads as "every API key is suddenly invalid". The
    # live version ends in the newline `base64` gave it; that newline is part
    # of the secret now.
    api_key_pepper: str = os.getenv("API_KEY_PEPPER", "dev-pepper")
    # Ed25519 seed (base64url, 32 raw bytes) the signed verification reports are
    # signed with (G4.3). Empty outside local/compose means reports refuse to
    # sign rather than sign with a development key.
    report_signing_key: str = _secret("REPORT_SIGNING_KEY")
    # The credential layer's own seed, same shape. Separate from the report key
    # because their blast radii are different: a compromised credential key has
    # to stop every live credential immediately, a compromised report key has
    # to leave archived documents checkable against the key that signed them
    # (G6.T6). Same refusal in the cloud.
    credential_signing_key: str = _secret("CREDENTIAL_SIGNING_KEY")
    verify_base_url: str = os.getenv("VERIFY_BASE_URL", "http://localhost:5173")
    # Public keys did.json lists beside the active one (base64url raw Ed25519,
    # comma-separated): the incoming key before it starts signing, the outgoing
    # key until the last credential it signed expires. Empty outside a
    # rotation — see the runbook in docs/credentials.html.
    vc_published_keys: str = os.getenv("VC_PUBLISHED_KEYS", "")

    face_service_url: str = os.getenv("FACE_SERVICE_URL", "")
    webhook_queue: str = os.getenv("WEBHOOK_QUEUE", "")  # full Cloud Tasks queue path
    notification_queue: str = os.getenv("NOTIFICATION_QUEUE", "")  # full Cloud Tasks queue path
    # Billing (G7). Empty = billing off for this environment: the Stripe client
    # refuses to call and the webhook door answers 503 rather than accepting
    # unverified bodies. api_base is a seam for stripe-mock in compose, never
    # something a deployed environment sets.
    stripe_api_key: str = _secret("STRIPE_API_KEY")
    stripe_webhook_secret: str = _secret("STRIPE_WEBHOOK_SECRET")
    stripe_api_base: str = os.getenv("STRIPE_API_BASE", "https://api.stripe.com")

    sendgrid_api_key: str = _secret("SENDGRID_API_KEY")
    notification_from_email: str = os.getenv("NOTIFICATION_FROM_EMAIL", "")
    # SMS has both a global cost flag and a tenant toggle. The global flag is
    # deliberately false unless Terraform opts the environment in.
    twilio_enabled: bool = os.getenv("TWILIO_ENABLED", "0") == "1"
    twilio_account_sid: str = os.getenv("TWILIO_ACCOUNT_SID", "")
    twilio_auth_token: str = _secret("TWILIO_AUTH_TOKEN")
    twilio_from_number: str = os.getenv("TWILIO_FROM_NUMBER", "")

    sql_dsn: str = os.getenv("VERITAS_SQL_DSN", "")  # set -> SQLStore replaces the in-memory store
    # Cloud flip (G0.8): connector pieces, Terraform-set when var.sql_store=true.
    sql_instance: str = os.getenv("VERITAS_SQL_INSTANCE", "")  # project:region:instance
    sql_db: str = os.getenv("VERITAS_SQL_DB", "veritas")
    sql_user: str = os.getenv("VERITAS_SQL_USER", "")

    ocr_provider: str = os.getenv("OCR_PROVIDER", "stub")  # stub | docai
    docai_location: str = os.getenv("DOCAI_LOCATION", "us")
    docai_processor_ocr: str = os.getenv("DOCAI_PROCESSOR_OCR", "")
    docai_processor_passport: str = os.getenv("DOCAI_PROCESSOR_PASSPORT", "")
    docai_processor_dl: str = os.getenv("DOCAI_PROCESSOR_DL", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "")  # pinned id, never "latest"

    # OpenSanctions/yente match API for sanctions/PEP screening; empty = disabled.
    screening_url: str = os.getenv("SCREENING_URL", "")
    screening_api_key: str = os.getenv("SCREENING_API_KEY", "")

    session_expiry_default_s: int = int(os.getenv("SESSION_EXPIRY_DEFAULT_S", "86400"))
    session_expiry_max_s: int = int(os.getenv("SESSION_EXPIRY_MAX_S", str(7 * 86400)))
    max_attempts_per_stage: int = 3
    upload_max_bytes: int = 8 * 1024 * 1024
    signed_url_ttl_s: int = 600


@lru_cache
def settings() -> Settings:
    return Settings()
