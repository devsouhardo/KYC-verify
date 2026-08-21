"""Issuer identity (G6.2): the did:web the credential layer signs as, the keys
published under it, and the compact JWS the issuer produces.

**One signer, not two.** The Ed25519 seed behind the signed verification
reports — REPORT_SIGNING_KEY, Secret Manager, wired to env by Terraform — is
the platform's signing identity, and the credential issuer reuses it rather
than minting a second identity for the same signer. app/report.py and the
Terraform secret both already say so. A relying party that has checked one of
our reports has met this key.

**Not Cloud KMS.** KMS offers no Ed25519 asymmetric-sign key; its P-256
alternative would mean a second key of a second algorithm for the same signer
while the reports stay on Ed25519. Secret Manager is where this repo's key
material lives by decision (DEVIATIONS.md: Vault -> Secret Manager), the seed
is already provisioned there, and Ed25519 is what the VC-JWT ecosystem
expects. So Ed25519 in Secret Manager, no KMS — and no algorithm deviation to
record, because none was made.

**did:web** resolves `https://<domain>/.well-known/did.json`. The domain is the
origin the hosted journey is served from, which is the origin Hosting rewrites
to this service — so the DID and the API answering for it cannot name different
hosts. Serving the document from the API rather than as a static file is what
makes rotation safe: the published keys are read out of the running signer's
configuration, so did.json can never advertise a key the signer isn't holding.
"""

import base64
import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app import report
from app.config import settings

ALG = "EdDSA"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def issuer_domain() -> str:
    """host[:port] of the origin that publishes our did.json."""
    return settings().verify_base_url.split("//", 1)[-1].split("/", 1)[0]


def issuer_did() -> str:
    """did:web percent-encodes the colon of a host:port (did:web §3.1), which
    is what makes a non-443 development origin expressible at all."""
    return "did:web:" + issuer_domain().replace(":", "%3A")


def key_id(public_key_b64: str) -> str:
    """Short, stable name for a published key. Same formula as
    report.key_id() — deliberately, so one key has one name across reports and
    credentials; test_vc_keys locks the two together."""
    return "vk1_" + hashlib.sha256(_unb64(public_key_b64)).hexdigest()[:16]


def published_keys() -> list[str]:
    """Every public key did.json lists, active first.

    The extras are keys we publish but do not sign with, which is what both
    halves of a rotation look like: the incoming key is published before it
    starts signing, and the outgoing key stays published until the last
    credential it signed has expired. See the runbook in docs/credentials.html.
    """
    active = report.public_key_b64()
    extra = [k.strip() for k in settings().vc_published_keys.split(",") if k.strip()]
    return [active] + [k for k in extra if k != active]


def active_key_id() -> str:
    return key_id(report.public_key_b64())


def verification_method_id(public_key_b64: str) -> str:
    return f"{issuer_did()}#{key_id(public_key_b64)}"


def did_document() -> dict:
    """The did:web document. JsonWebKey2020 over an OKP JWK rather than
    multibase: it is the same encoding the JWS header already uses, so a
    verifier needs one decoder instead of two."""
    did = issuer_did()
    methods = [
        {
            "id": verification_method_id(pub),
            "type": "JsonWebKey2020",
            "controller": did,
            "publicKeyJwk": {"kty": "OKP", "crv": "Ed25519", "x": pub},
        }
        for pub in published_keys()
    ]
    return {
        "@context": ["https://www.w3.org/ns/did/v1", "https://w3id.org/security/suites/jws-2020/v1"],
        "id": did,
        "verificationMethod": methods,
        # Issuing a credential is an assertion, so that is the only relationship
        # this key is authorised for. Nothing here authenticates as the issuer
        # or agrees keys with anyone.
        "assertionMethod": [m["id"] for m in methods],
    }


def sign(payload: dict, *, typ: str) -> str:
    """Compact JWS over `payload`, signed by the active issuer key.

    `kid` is the full DID fragment, so a verifier who has only the token can
    resolve the exact key without guessing which of our published keys to try.
    """
    import jwt

    return jwt.encode(
        payload, report.signing_key(), algorithm=ALG,
        headers={"typ": typ, "kid": verification_method_id(report.public_key_b64())},
    )


def public_key_for(kid: str) -> Ed25519PublicKey | None:
    """Resolve a `kid` against the keys we publish — never against the key the
    token names. A token signed by a key that has been retired out of did.json
    stops verifying here, which is the point of retiring it."""
    wanted = kid.rsplit("#", 1)[-1]
    for pub in published_keys():
        if key_id(pub) == wanted:
            return Ed25519PublicKey.from_public_bytes(_unb64(pub))
    return None


def verify(token: str, *, typ: str | None = None, **options) -> dict:
    """Decode a token this issuer signed, or raise.

    The key comes from the header's `kid` resolved against our published keys,
    and the algorithm is pinned to EdDSA — the token's own `alg` never chooses
    either. Passing a public key object rather than a secret also makes the
    classic HMAC confusion impossible: there is no shared secret to confuse it
    with.
    """
    import jwt

    header = jwt.get_unverified_header(token)
    if typ is not None and header.get("typ") != typ:
        raise jwt.InvalidTokenError(f"expected typ {typ}, found {header.get('typ')!r}")
    key = public_key_for(header.get("kid", ""))
    if key is None:
        raise jwt.InvalidTokenError("signed by a key this issuer does not publish")
    return jwt.decode(token, key, algorithms=[ALG], **options)
