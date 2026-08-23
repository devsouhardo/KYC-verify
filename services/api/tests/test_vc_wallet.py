"""G6.6 — the holder wallet: keeping a credential and getting it back.

The assertions here are real ones. A test that stubs out signature checking
would pass against a wallet that opens for anybody, which is the single failure
this module exists to prevent — so the tests mint a P-256 key, build the
authenticator data and client data a browser would, and sign them.
"""

import base64
import hashlib
import json
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import state  # noqa: E402
from app.auth import mint_key  # noqa: E402
from app.db import store  # noqa: E402
from app.main import app  # noqa: E402
from app.vc import wallet  # noqa: E402

client = TestClient(app)
CUS = "cus_wallet"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class Authenticator:
    """The phone's half of WebAuthn, in twenty lines. Enough to be checked
    properly, which is the point."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.count = 0

    def public_key(self) -> str:
        return b64(self.key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ))

    def client_data(self, challenge: str, *, kind: str, origin: str | None = None) -> str:
        return json.dumps({
            "type": kind,
            "challenge": b64(challenge.encode()),
            "origin": origin or wallet.origin(),
        })

    def auth_data(self, *, rp_id: str | None = None, user_present: bool = True,
                  user_verified: bool = True, count: int | None = None) -> bytes:
        rp_hash = hashlib.sha256((rp_id or wallet.rp_id()).encode()).digest()
        flags = (0x01 if user_present else 0x00) | (0x04 if user_verified else 0x00)
        self.count = self.count + 1 if count is None else count
        return rp_hash + bytes([flags]) + self.count.to_bytes(4, "big")

    def assertion(self, challenge: str, **kw) -> dict:
        client_data = self.client_data(challenge, kind="webauthn.get", origin=kw.pop("origin", None))
        auth_data = self.auth_data(**kw)
        signed = auth_data + hashlib.sha256(client_data.encode()).digest()
        return {
            "challenge": challenge,
            "client_data_json": client_data,
            "authenticator_data": b64(auth_data),
            "signature": b64(self.key.sign(signed, ec.ECDSA(hashes.SHA256()))),
        }


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", CUS, {"name": "Wallet"})
    store().put("levels", "lv_wallet", {
        "id": "lv_wallet", "customer_id": CUS, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
        "issue_credential": True, "credential_claims": ["full_name", "date_of_birth"],
    })
    return mint_key(CUS, live=False, scopes=["sessions", "credentials"])


def _approved(key: str, reference: str, *, email: str = "") -> str:
    body = {"level": "lv_wallet", "reference": reference}
    if email:
        body["applicant_email"] = email
    r = client.post("/v1/sessions", json=body, headers={"Authorization": f"Bearer {key}"})
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})
    assert store().get("sessions", r.json()["id"])["status"] == state.APPROVED
    return token


_BOUND: dict[str, Authenticator] = {}


def _bind_reuse(session_token: str, vc_id: str) -> tuple[Authenticator, str]:
    """The authenticator already bound to this credential."""
    return _BOUND[vc_id], vc_id


def _bind(session_token: str) -> tuple[Authenticator, str]:
    start = client.post("/j/credential/challenge", json={"token": session_token}).json()
    auth = Authenticator()
    r = client.post("/j/credential/passkey", json={
        "token": session_token, "challenge": start["challenge"],
        "client_data_json": auth.client_data(start["challenge"], kind="webauthn.create"),
        "public_key": auth.public_key(), "credential_id": "cred-1",
    })
    assert r.status_code == 200, r.text
    _BOUND[start["vc_id"]] = auth
    return auth, start["vc_id"]


# ---- the offer, on the journey side ----

def test_the_journey_door_names_what_would_be_kept(key):
    token = _approved(key, "wallet-1")
    view = client.get(f"/j/credential?token={token}").json()
    assert set(view["claims"]) == {"full_name", "date_of_birth"}
    assert view["trust_level"] == 3
    assert view["has_passkey"] is False
    # Not the holder's business, and not shown: which session, which bit.
    assert "session_id" not in view and "status_list_index" not in view


def test_a_session_with_no_credential_has_nothing_to_keep(key):
    store().put("levels", "lv_nowallet", {
        "id": "lv_nowallet", "customer_id": CUS, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_nowallet", "reference": "none"},
                    headers={"Authorization": f"Bearer {key}"})
    token = r.json()["url"].rsplit("/s/", 1)[1]
    assert client.get(f"/j/credential?token={token}").status_code == 404


# ---- the passkey is the account ----

def test_a_bound_passkey_opens_the_wallet(key):
    token = _approved(key, "wallet-2")
    auth, vc_id = _bind(token)
    assert client.get(f"/j/credential?token={token}").json()["has_passkey"] is True

    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    view = client.post("/w/open", json={"vc_id": vc_id, **auth.assertion(challenge)})
    assert view.status_code == 200, view.text
    assert set(view.json()["claims"]) == {"full_name", "date_of_birth"}


def test_somebody_elses_passkey_does_not_open_it(key):
    """The whole security of the wallet in one assertion."""
    token = _approved(key, "wallet-3")
    _, vc_id = _bind(token)
    stranger = Authenticator()

    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    r = client.post("/w/open", json={"vc_id": vc_id, **stranger.assertion(challenge)})
    assert r.status_code == 401 and r.json()["error"]["code"] == "passkey_rejected"


@pytest.mark.parametrize("break_it,why", [
    (lambda a, c: {**a.assertion(c), "signature": b64(b"\x00" * 70)}, "a forged signature"),
    (lambda a, c: a.assertion(c, rp_id="evil.example"), "a passkey scoped to another site"),
    (lambda a, c: a.assertion(c, user_present=False), "an authenticator signing in a drawer"),
    (lambda a, c: a.assertion(c, user_verified=False), "a bare tap with no biometric or PIN"),
    (lambda a, c: a.assertion(c, origin="https://evil.example"), "an assertion collected on another origin"),
])
def test_every_check_in_the_ceremony_is_enforced(key, break_it, why):
    token = _approved(key, f"wallet-check-{abs(hash(why)) % 1000}")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    r = client.post("/w/open", json={"vc_id": vc_id, **break_it(auth, challenge)})
    assert r.status_code == 401, f"accepted {why}"


def test_an_assertion_cannot_be_replayed(key):
    token = _approved(key, "wallet-replay")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    proof = auth.assertion(challenge)
    assert client.post("/w/open", json={"vc_id": vc_id, **proof}).status_code == 200
    again = client.post("/w/open", json={"vc_id": vc_id, **proof})
    assert again.status_code == 401


def test_an_assertion_from_a_counterless_authenticator_cannot_be_replayed(key):
    """Apple's platform authenticators report a signature counter of 0 forever.
    Leaning on the counter alone left Face ID — the single most likely way this
    feature is used — with no replay protection inside the challenge's
    lifetime, so the challenge is spent as well."""
    token = _approved(key, "wallet-replay-0")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    proof = auth.assertion(challenge, count=0)
    assert client.post("/w/open", json={"vc_id": vc_id, **proof}).status_code == 200
    assert client.post("/w/open", json={"vc_id": vc_id, **proof}).status_code == 401
    # And a fresh challenge still works, so spending one is not a lockout.
    fresh = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    assert client.post("/w/open", json={"vc_id": vc_id, **auth.assertion(fresh, count=0)}).status_code == 200


def test_a_bound_wallet_cannot_be_rebound(key):
    """This door is authed by the journey session token, which the platform's
    request log already sees (docs/privacy.html). Without this, reading that log
    would let somebody re-bind a wallet its owner had already secured."""
    token = _approved(key, "wallet-rebind")
    _, vc_id = _bind(token)
    attacker = Authenticator()

    start = client.post("/j/credential/challenge", json={"token": token}).json()
    r = client.post("/j/credential/passkey", json={
        "token": token, "challenge": start["challenge"],
        "client_data_json": attacker.client_data(start["challenge"], kind="webauthn.create"),
        "public_key": attacker.public_key(), "credential_id": "attacker",
    })
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_bound"

    # And the original passkey still opens it.
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    owner, _ = _bind_reuse(token, vc_id)
    assert client.post("/w/open", json={"vc_id": vc_id, **owner.assertion(challenge)}).status_code == 200


def test_a_link_cannot_downgrade_a_wallet_behind_a_passkey(key):
    """Same door, same reasoning: minting a bearer link for a wallet already
    behind a passkey hands it to whoever holds the session token."""
    token = _approved(key, "wallet-downgrade", email="holder@example.com")
    _bind(token)
    r = client.post("/j/credential/link", json={"token": token})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_bound"


def test_a_challenge_minted_for_another_credential_is_refused(key):
    one, two = _approved(key, "wallet-x1"), _approved(key, "wallet-x2")
    auth, vc_one = _bind(one)
    _, vc_two = _bind(two)
    borrowed = client.post("/w/challenge", json={"vc_id": vc_two}).json()["challenge"]
    r = client.post("/w/open", json={"vc_id": vc_one, **auth.assertion(borrowed)})
    assert r.status_code == 400 and r.json()["error"]["code"] == "challenge_invalid"


# ---- the emailed fallback ----

def test_the_link_opens_the_wallet_and_is_stored_hashed(key):
    token = _approved(key, "wallet-link", email="holder@example.com")
    issued = client.post("/j/credential/link", json={"token": token}).json()
    assert issued["sent"] is False or issued["sent"] is True  # queueing is best-effort
    raw = issued["url"].split("/w/")[1].split("?")[0]
    vc_id = issued["url"].split("vc=")[1]

    assert client.post("/w/open", json={"vc_id": vc_id, "link": raw}).status_code == 200
    assert client.post("/w/open", json={"vc_id": vc_id, "link": "wl_wrong"}).status_code == 401
    # A database copy must not be enough to open somebody's wallet.
    held = store().get("credentials", vc_id)["holder"]["link_hash"]
    assert raw not in held and len(held) == 64


def test_a_link_expires(key):
    """T-HR-3. A link in an old inbox was a permanent bearer credential for
    that wallet, and an inbox is not a vault."""
    import time

    token = _approved(key, "wallet-link-expiry", email="holder@example.com")
    issued = client.post("/j/credential/link", json={"token": token}).json()
    raw = issued["url"].split("/w/")[1].split("?")[0]
    vc_id = issued["url"].split("vc=")[1]
    assert client.post("/w/open", json={"vc_id": vc_id, "link": raw}).status_code == 200

    record = store().get("credentials", vc_id)
    assert record["holder"]["link_expires_at"] > time.time()
    record["holder"]["link_expires_at"] = time.time() - 1
    store().put("credentials", vc_id, record)

    r = client.post("/w/open", json={"vc_id": vc_id, "link": raw})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "link_expired"
    assert "new one" in r.json()["error"]["message"]


def test_a_wrong_token_never_says_expired(key):
    """Answering "expired" to a token that was never issued would confirm a
    wallet is there, which the generic refusal exists to withhold."""
    import time

    token = _approved(key, "wallet-link-oracle", email="holder@example.com")
    issued = client.post("/j/credential/link", json={"token": token}).json()
    vc_id = issued["url"].split("vc=")[1]
    record = store().get("credentials", vc_id)
    record["holder"]["link_expires_at"] = time.time() - 1
    store().put("credentials", vc_id, record)

    r = client.post("/w/open", json={"vc_id": vc_id, "link": "wl_wrong"})
    assert r.json()["error"]["code"] == "link_invalid"


def test_issuing_a_second_link_retires_the_first(key):
    """Pinned because it is what keeps the expiry a ceiling on one link rather
    than on a growing set of them."""
    token = _approved(key, "wallet-link-replace", email="holder@example.com")
    first = client.post("/j/credential/link", json={"token": token}).json()["url"]
    second = client.post("/j/credential/link", json={"token": token}).json()["url"]
    vc_id = first.split("vc=")[1]

    assert client.post("/w/open", json={"vc_id": vc_id, "link": first.split("/w/")[1].split("?")[0]}).status_code == 401
    assert client.post("/w/open", json={"vc_id": vc_id, "link": second.split("/w/")[1].split("?")[0]}).status_code == 200


# ---- what a holder can do with it ----

def _ask(key: str) -> str:
    """A verifier's presentation request, through the door a verifier uses."""
    r = client.post("/v1/credentials/presentation-request", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201, r.text
    return r.json()["request"]


def test_a_presentation_carries_only_the_chosen_claims(key):
    from app.vc.keys import verify as verify_token

    token = _approved(key, "wallet-present")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    r = client.post("/w/present", json={
        "vc_id": vc_id, **auth.assertion(challenge), "claims": ["full_name"], "request": _ask(key),
    })
    assert r.status_code == 200, r.text

    payload = verify_token(r.json()["presentation"], typ=wallet.PRESENTATION_TYP, audience=CUS)
    assert payload["type"] == ["VerifiablePresentation"]
    assert set(payload["credentialSubject"]) == {"id", "full_name"}
    assert payload["credentialId"] == vc_id
    # A signed credential cannot have claims removed, so withholding means
    # signing something narrower — and something short-lived.
    assert payload["exp"] - payload["nbf"] == wallet.PRESENTATION_TTL_S
    assert "1990-01-31" not in r.json()["presentation"]


def test_a_presentation_names_the_verifier_that_asked_for_it(key):
    """T-PR-1. Without an audience and the verifier's own nonce a presentation
    is a five-minute bearer token, and the verifier who receives it can relay
    it to the next one as if they were the holder."""
    from app.vc.keys import verify as verify_token

    token = _approved(key, "wallet-audience")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    request = _ask(key)
    r = client.post("/w/present", json={
        "vc_id": vc_id, **auth.assertion(challenge), "claims": [], "request": request,
    })
    assert r.status_code == 200, r.text

    payload = verify_token(r.json()["presentation"], typ=wallet.PRESENTATION_TYP, audience=CUS)
    asked = verify_token(request, typ=wallet.REQUEST_TYP, options={"verify_aud": False})
    assert payload["aud"] == CUS
    # The verifier's own nonce, echoed — not one we made up, which would prove
    # nothing about which session this answers.
    assert payload["nonce"] == asked["n"]


def test_a_presentation_without_a_request_is_refused(key):
    """There is nobody to address it to, so there is nothing safe to mint."""
    token = _approved(key, "wallet-no-request")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    r = client.post("/w/present", json={"vc_id": vc_id, **auth.assertion(challenge), "claims": []})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "request_required"


def test_a_stale_request_is_refused_before_the_passkey_is_spent(key):
    """A holder who pasted an expired code should not have to re-do Face ID to
    find out — so the request is checked first, and the challenge survives."""
    token = _approved(key, "wallet-stale-request")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    assertion = auth.assertion(challenge)

    r = client.post("/w/present", json={"vc_id": vc_id, **assertion, "claims": [], "request": "not-a-request"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "request_invalid"

    # Same assertion, real request: it still works, so nothing was burned.
    r = client.post("/w/present", json={"vc_id": vc_id, **assertion, "claims": [], "request": _ask(key)})
    assert r.status_code == 200, r.text


def test_the_holders_delete_actually_revokes(key):
    """Unlike a tenant erasing their records, this is the person saying the
    credential should stop working. Leaving it valid would be a lie."""
    token = _approved(key, "wallet-delete")
    auth, vc_id = _bind(token)
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    assert client.post("/w/delete", json={"vc_id": vc_id, **auth.assertion(challenge)}).status_code == 200

    record = store().get("credentials", vc_id)
    assert record["revoked"] is True
    assert record["claims"] == {} and record["payload_jwt"] == "" and record["holder"] == {}
    # And the bit is set in the published list, so a verifier learns it too.
    from app.vc import status

    index = record["status_list_index"]
    assert status.is_set(status.revoked_bits(status.list_id_for(index)), index, status.list_id_for(index))


def test_erasing_a_session_drops_the_holder_binding(key):
    """A passkey and a link hash tie a device to a person; once the person's
    data is gone they outlive their purpose."""
    from app.erasure import erase_session

    token = _approved(key, "wallet-erase", email="holder@example.com")
    _, vc_id = _bind(token)
    client.post("/j/credential/link", json={"token": token})
    session_id = store().get("credentials", vc_id)["session_id"]

    erase_session(session_id, actor="test")
    assert store().get("credentials", vc_id)["holder"] == {}
