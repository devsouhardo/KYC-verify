"""Holder wallet (G6.6): how an applicant keeps the credential their
verification earned, and gets it back later.

**The passkey is the account.** There is no password, no email/password pair,
no account at all — the credential is retrieved by proving possession of the
authenticator that was bound to it. That is the only design here that is both
usable on a phone and not a new set of credentials for someone to lose.

**The verification is real, or it is theatre.** A "Save with Face ID" button
whose assertion nobody checks is worse than no button: it teaches the holder
that their face guards something when a copied link would open it. So the
assertion is verified properly — challenge, origin, RP id hash, user-present
flag, signature, and a signature counter that must move forward.

**No new dependency for it.** Registration reads the public key through the
browser's own `getPublicKey()`, which hands back DER SPKI and skips the CBOR
attestation object entirely; `cryptography` — already here for the report
signer — loads that and verifies the assertion. A WebAuthn library would be a
supply-chain addition to do what a hundred lines of standard checks do.

**Challenges are signed, not stored.** A challenge is a short-lived JWT under
the issuer key, so there is no per-attempt row to write, expire, or leak. The
replay window it leaves is closed by the signature counter, which is what the
counter is for.

**A presentation is addressed, never bearer.** The holder answers a verifier's
signed request, and what comes back carries that verifier's audience and nonce.
Without both, a presentation handed to one verifier is a five-minute bearer
token they can relay to the next one — which is the failure the whole layer
exists to prevent.

**The emailed link is the fallback, and it is a bearer token.** Anyone holding
it can open the wallet, which is the honest property of every magic link. It is
stored hashed, the way API keys are, and it expires — an email nobody deleted
should not be a key to somebody's wallet a year later. It is offered because a
holder who changes phones has no passkey any more and their credential should
not die with the handset.
"""

import base64
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException

from app.config import settings
from app.db import store
from app.vc.keys import sign, verify as verify_jwt

CHALLENGE_TYP = "webauthn-challenge+jwt"
CHALLENGE_TTL_S = 120
PRESENTATION_TYP = "vp+jwt"
# A presentation is shown to a verifier in the moment. Long enough to scan and
# check, short enough that a screenshot of one is not a lasting credential.
PRESENTATION_TTL_S = 300
# A retrieval link sits in an inbox, and an inbox is not a vault. Thirty days
# is long enough to cover the reason it exists — a holder changing phones —
# and short enough that a forgotten email stops being a key to somebody's
# wallet. Issuing a fresh one always replaces it, so this is a ceiling on the
# newest link rather than a queue of them.
LINK_TTL_S = 30 * 24 * 3600
REQUEST_TYP = "vp-request+jwt"
# The verifier's ask is scanned and answered in one sitting, so it gets the
# same budget as the passkey ceremony above.
REQUEST_TTL_S = 120


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def rp_id() -> str:
    """The origin's hostname, without the port: WebAuthn scopes a passkey to a
    domain, and a port is not part of that scope."""
    return settings().verify_base_url.split("//", 1)[-1].split("/", 1)[0].split(":")[0]


def origin() -> str:
    return settings().verify_base_url.rstrip("/")


def _link_hash(token: str) -> str:
    return hashlib.sha256((settings().api_key_pepper + token).encode()).hexdigest()


def challenge(vc_id: str) -> str:
    """A single-use challenge: signed, short-lived, naming the credential it is
    for so one minted for another wallet cannot open this one, and carrying a
    nonce.

    The nonce is load-bearing, not decoration. Ed25519 signatures are
    deterministic, so without it two challenges minted for the same credential
    in the same second are byte-identical — which would both refuse a
    legitimate second attempt inside that second, and make "this challenge has
    been spent" mean "any challenge from this second has been spent"."""
    return sign(
        {"vc": vc_id, "n": secrets.token_urlsafe(9), "exp": int(time.time()) + CHALLENGE_TTL_S},
        typ=CHALLENGE_TYP,
    )


def _spend_challenge(token: str, vc_id: str) -> None:
    import jwt

    try:
        claims = verify_jwt(token, typ=CHALLENGE_TYP)
    except jwt.InvalidTokenError:
        raise HTTPException(400, {"error": {"code": "challenge_invalid", "message": "That took too long. Try again."}})
    if claims.get("vc") != vc_id:
        raise HTTPException(400, {"error": {"code": "challenge_invalid", "message": "That took too long. Try again."}})


def presentation_request(customer_id: str, *, live: bool) -> str:
    """The verifier's half of a presentation: who is asking, and a nonce that
    makes the answer usable exactly once.

    Signed, not stored — the same rule the WebAuthn challenge above follows,
    for the same reason. Signed rather than taken on the holder client's word,
    too: an audience a caller can type is an audience an attacker can type, and
    then naming the verifier proves nothing.
    """
    return sign({
        "aud": customer_id,
        "live": live,
        "n": secrets.token_urlsafe(12),
        "exp": int(time.time()) + REQUEST_TTL_S,
    }, typ=REQUEST_TYP)


def read_request(token: str) -> dict:
    """-> the verifier's claims, or refuse. `verify_aud` is off because we are
    reading the audience, not being it."""
    import jwt

    try:
        return verify_jwt(token, typ=REQUEST_TYP, options={"verify_aud": False})
    except jwt.InvalidTokenError:
        raise HTTPException(400, {"error": {"code": "request_invalid", "message": "That request has expired. Ask the business for a new one."}})


def _holder(vc_id: str) -> dict:
    record = store().get("credentials", vc_id)
    if not record:
        raise HTTPException(404, {"error": {"code": "not_found", "message": "No such credential."}})
    return record


def bind_passkey(vc_id: str, *, challenge_token: str, client_data_json: str, public_key: str, credential_id: str) -> dict:
    """Finish a WebAuthn registration: check the ceremony, keep the key.

    `public_key` is DER SPKI straight from the browser's `getPublicKey()`. If
    the browser could not produce one — an authenticator using an algorithm it
    will not export — the caller falls back to the emailed link rather than
    storing something it cannot verify against later.
    """
    record = _holder(vc_id)
    if (record.get("holder") or {}).get("public_key"):
        # First binding wins. This endpoint is authed by the journey session
        # token, which docs/privacy.html already records as reaching the
        # platform's request log — so anyone who reads that log could otherwise
        # re-bind a wallet its owner had already secured and take it over.
        # Replacing a lost passkey needs proof of the current one, which is
        # its own flow and not this one.
        raise HTTPException(409, {"error": {"code": "already_bound", "message": "A passkey is already saved for this credential."}})
    _check_client_data(client_data_json, expected_type="webauthn.create", challenge_token=challenge_token)
    _spend_challenge(challenge_token, vc_id)
    try:
        from cryptography.hazmat.primitives.serialization import load_der_public_key

        load_der_public_key(unb64(public_key))
    except Exception:
        raise HTTPException(400, {"error": {"code": "passkey_unsupported", "message": "This device's passkey cannot be used here. Use the email link instead."}})

    holder = {**(record.get("holder") or {}), "credential_id": credential_id, "public_key": public_key, "sign_count": 0}
    store().put("credentials", vc_id, {**record, "holder": holder})
    return {"bound": True, "wallet_url": wallet_url(vc_id)}


def open_with_passkey(vc_id: str, *, challenge_token: str, client_data_json: str, authenticator_data: str, signature: str) -> dict:
    """Verify a WebAuthn assertion, or refuse. This is the whole security of
    the wallet: everything else is a screen."""
    record = _holder(vc_id)
    holder = record.get("holder") or {}
    if not holder.get("public_key"):
        raise HTTPException(400, {"error": {"code": "no_passkey", "message": "No passkey is saved for this credential."}})

    _check_client_data(client_data_json, expected_type="webauthn.get", challenge_token=challenge_token)
    _spend_challenge(challenge_token, vc_id)

    auth_data = unb64(authenticator_data)
    if len(auth_data) < 37:
        raise _rejected()
    # Bytes 0-31 are sha256(rpId): a passkey minted for another site must not
    # open this one even if its assertion is otherwise perfect.
    if not hmac.compare_digest(auth_data[:32], hashlib.sha256(rp_id().encode()).digest()):
        raise _rejected()
    # Flags byte. Bit 0 is user-present: without it an authenticator could sign
    # in a drawer. Bit 2 is user-verified — the biometric or PIN actually
    # happened, rather than a bare tap. The registration options ask for
    # `userVerification: "required"`, but those are *client* options: an
    # attacker writes their own client. The flag is the only place the server
    # learns whether it happened.
    if not auth_data[32] & 0x01 or not auth_data[32] & 0x04:
        raise _rejected()

    signed = auth_data + hashlib.sha256(client_data_json.encode()).digest()
    if not _signature_ok(holder["public_key"], unb64(signature), signed):
        raise _rejected()

    # Two replay defences, because the first one is absent on the commonest
    # device. The signature counter only helps when the authenticator keeps
    # one, and Apple's platform authenticators report 0 forever — so relying on
    # it alone left Face ID, the single most likely way this feature is used,
    # with no replay protection inside the challenge's lifetime.
    #
    # So the challenge is spent as well: an assertion carries the challenge it
    # was signed over, and a challenge is accepted once per credential. An
    # attacker replaying a captured assertion has to reuse its challenge, which
    # by then is burned.
    spent = hashlib.sha256(challenge_token.encode()).hexdigest()
    if hmac.compare_digest(holder.get("last_challenge", ""), spent):
        raise _rejected()
    count = int.from_bytes(auth_data[33:37], "big")
    if count and count <= holder.get("sign_count", 0):
        raise _rejected()
    holder = {**holder, "last_challenge": spent, **({"sign_count": count} if count else {})}
    store().put("credentials", vc_id, {**record, "holder": holder})
    return {**record, "holder": holder}


def _rejected() -> HTTPException:
    """One message for every failure mode. Which check failed is information an
    attacker can use to iterate and a holder can do nothing with."""
    return HTTPException(401, {"error": {"code": "passkey_rejected", "message": "We couldn't confirm it's you. Try again."}})


def _check_client_data(client_data_json: str, *, expected_type: str, challenge_token: str) -> None:
    import json

    try:
        data = json.loads(client_data_json)
    except ValueError:
        raise _rejected()
    if data.get("type") != expected_type:
        raise _rejected()
    if not hmac.compare_digest(str(data.get("challenge", "")), b64(challenge_token.encode())):
        raise _rejected()
    # The origin the browser actually signed. Locally the journey is served
    # from a different port than the API, so the check is against the journey
    # origin — which is the one a passkey is scoped to.
    if data.get("origin") != origin():
        raise _rejected()


def _signature_ok(public_key_b64: str, signature: bytes, signed: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    try:
        key = load_der_public_key(unb64(public_key_b64))
        if isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        elif isinstance(key, ed25519.Ed25519PublicKey):
            key.verify(signature, signed)
        elif isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        else:
            return False
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def issue_link(vc_id: str) -> str:
    """Mint the emailed retrieval link. The raw token is returned once and
    stored only as a hash, exactly like an API key: a database copy must not be
    enough to open somebody's wallet.

    Refused once a passkey is bound, for the same reason rebinding is: this
    door is authed by the session token, and minting a bearer link for a wallet
    that is already behind a passkey would downgrade it for whoever holds that
    token. The journey offers one or the other, never both, so nothing
    legitimate wants this."""
    record = _holder(vc_id)
    if (record.get("holder") or {}).get("public_key"):
        raise HTTPException(409, {"error": {"code": "already_bound", "message": "This credential is kept with a passkey."}})
    token = "wl_" + secrets.token_urlsafe(24)
    holder = {
        **(record.get("holder") or {}),
        "link_hash": _link_hash(token),
        "link_expires_at": time.time() + LINK_TTL_S,
    }
    store().put("credentials", vc_id, {**record, "holder": holder})
    return f"{origin()}/w/{token}?vc={vc_id}"


def open_with_link(vc_id: str, token: str) -> dict:
    record = _holder(vc_id)
    holder = record.get("holder") or {}
    held = holder.get("link_hash")
    if not held or not hmac.compare_digest(held, _link_hash(token)):
        raise HTTPException(401, {"error": {"code": "link_invalid", "message": "This link is no longer valid. Ask for a new one."}})
    # After the hash compare, deliberately: answering "expired" to a wrong
    # token would confirm a link exists for this wallet, which is a fact the
    # generic refusal above exists to withhold. A link minted before this TTL
    # landed has no expiry recorded and is treated as expired, which is the
    # point of the change rather than an edge case to grandfather.
    if time.time() > holder.get("link_expires_at", 0):
        raise HTTPException(401, {"error": {"code": "link_expired", "message": "This link has expired. Ask for a new one."}})
    return record


def wallet_url(vc_id: str) -> str:
    return f"{origin()}/w?vc={vc_id}"


def present(record: dict, claims: list[str], *, audience: str, nonce: str) -> str:
    """A presentation over the chosen claims, addressed to one verifier.

    A signed credential cannot have claims removed from it — the signature
    covers all of them — so withholding means signing something narrower. This
    is that: short-lived, its own media type, naming the credential it came
    from, and never registered as a credential itself.

    It is also **bound to the verifier it is shown to**, which is what stops it
    being a bearer token for its five minutes. `aud` names who asked, so a
    verifier who receives one cannot relay it onward as if they were the
    holder; `nonce` is the verifier's own, so even the right verifier cannot
    replay it into a second session. Either half alone leaves a relay open.
    """
    from app.vc.issue import subject_uri
    from app.vc.keys import issuer_did

    now = int(time.time())
    held = record["claims"]
    return sign({
        "@context": ["https://www.w3.org/ns/credentials/v2"],
        "type": ["VerifiablePresentation"],
        "holder": subject_uri(record["subject_id"]),
        "credentialSubject": {
            "id": subject_uri(record["subject_id"]),
            **{name: held[name] for name in claims if name in held},
        },
        "trustLevel": record["trust_level"],
        "credentialId": record["vc_id"],
        "iss": issuer_did(),
        "sub": subject_uri(record["subject_id"]),
        "aud": audience,
        "nonce": nonce,
        "nbf": now,
        "exp": now + PRESENTATION_TTL_S,
    }, typ=PRESENTATION_TYP)
