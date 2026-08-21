"""Issuer identity (G6.2): the did:web the credential layer signs as, the keys
published under it, and the compact JWS the issuer produces.

**Its own key, because the blast radii differ.** G6.2 reused
REPORT_SIGNING_KEY here, which was the right call while nothing was in
circulation: one key, one key id, and a relying party who had checked one of
our signed reports had already met it. The cost was that a single compromise
invalidated both surfaces at once, and their recoveries are not the same
shape — reports are archived documents checked against the key that signed
them, credentials are live and have to stop working immediately. You cannot
handle one well and the other badly with one key. So CREDENTIAL_SIGNING_KEY is
its own Ed25519 seed in its own Secret Manager secret (G6.T6), and the report
key is not published in did.json once the transition window closes.

The two key ids are computed by the same formula over different keys, which is
deliberate: `vk1_<16 hex>` means "a Veritas signing key" on both surfaces, and
which key a token was signed by is answered by the id, not by the format.

**Not Cloud KMS.** KMS offers no Ed25519 asymmetric-sign key, and its P-256
alternative would put the credential signer on a different algorithm from the
report signer for no gain. Secret Manager is where this repo's key material
lives by decision (DEVIATIONS.md: Vault -> Secret Manager) and Ed25519 is what
the VC-JWT ecosystem expects. So Ed25519 in Secret Manager, no KMS — and no
algorithm deviation to record, because none was made.

**did:web** resolves `https://<domain>/.well-known/did.json`. The domain is the
origin the hosted journey is served from, which is the origin Hosting rewrites
to this service — so the DID and the API answering for it cannot name different
hosts. Serving the document from the API rather than as a static file is what
makes rotation safe: the published keys are read out of the running signer's
configuration, so did.json can never advertise a key the signer isn't holding.
"""

import base64
import hashlib

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.config import settings
from app.storage import emulated

ALG = "EdDSA"

# 32 bytes, no security value: local and compose sign credentials with this so
# the whole layer is exercisable without a cloud secret. Never reachable in the
# cloud. Deliberately not report.DEV_SEED — if the two development keys were
# equal, every test asserting the surfaces are separate would pass vacuously.
DEV_SEED = b"veritas-dev-credential-seed!!!!!"[:32]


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


def signing_key() -> Ed25519PrivateKey:
    """The credential signer. Refuses to fall back to the development key in
    the cloud, exactly as report.signing_key() does — a credential signed by a
    seed that is in the source tree is worse than no credential."""
    configured = settings().credential_signing_key
    if configured:
        return Ed25519PrivateKey.from_private_bytes(_unb64(configured))
    if settings().local or emulated():
        return Ed25519PrivateKey.from_private_bytes(DEV_SEED)
    raise RuntimeError("CREDENTIAL_SIGNING_KEY is not configured; refusing to sign with a development key")


def public_key_b64() -> str:
    return _b64(signing_key().public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw,
    ))


def key_id(public_key_b64: str) -> str:
    """Short, stable name for a published key. Same formula as
    report.key_id() over a different key: `vk1_` means "a Veritas signing key"
    on both surfaces, and which key signed a token is answered by the id, not
    by the shape of it."""
    return "vk1_" + hashlib.sha256(_unb64(public_key_b64)).hexdigest()[:16]


def published_keys() -> list[str]:
    """Every public key did.json lists, active first.

    The extras are keys we publish but do not sign with, which is what both
    halves of a rotation look like: the incoming key is published before it
    starts signing, and the outgoing key stays published until the last
    credential it signed has expired. See the runbook in docs/credentials.html.

    It is also how the report key stops being the credential signer without
    breaking the credentials it already signed: publish its public half here
    for the lifetime of those credentials, then drop it. Nothing else in the
    codebase needs to know a transition is happening.
    """
    active = public_key_b64()
    extra = [k.strip() for k in settings().vc_published_keys.split(",") if k.strip()]
    return [active] + [k for k in extra if k != active]


def active_key_id() -> str:
    return key_id(public_key_b64())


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
        payload, signing_key(), algorithm=ALG,
        headers={"typ": typ, "kid": verification_method_id(public_key_b64())},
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
