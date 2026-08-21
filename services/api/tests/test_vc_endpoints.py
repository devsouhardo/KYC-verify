"""G6.4 — the credential endpoints and the published status list. The
three-way verify (valid, tampered, revoked) is the one that matters: it is the
question every relying party asks."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import gzip  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import state  # noqa: E402
from app.auth import mint_key  # noqa: E402
from app.db import store  # noqa: E402
from app.main import app  # noqa: E402
from app.vc import status  # noqa: E402

client = TestClient(app)
CUS = "cus_vcapi"
LEVEL = "lv_vcapi"


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", CUS, {"name": "VC API"})
    store().put("levels", LEVEL, {
        "id": LEVEL, "customer_id": CUS, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
        "issue_credential": True,
    })
    return mint_key(CUS, live=False, scopes=["sessions", "credentials", "erasure"])


@pytest.fixture(scope="module")
def sessionless_key() -> str:
    return mint_key(CUS, live=False, scopes=["sessions"])


def auth(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


def _approved(key: str, reference: str) -> str:
    """A real journey to an approval, so the credential under test is one the
    system actually produced."""
    r = client.post("/v1/sessions", json={"level": LEVEL, "reference": reference}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})
    assert store().get("sessions", sid)["status"] == state.APPROVED
    return sid


@pytest.fixture()
def credential(key):
    sid = _approved(key, "vc-endpoints")
    vc_id = store().get("sessions", sid)["credential_issued"]
    return client.get(f"/v1/credentials/{vc_id}", headers=auth(key)).json()


# ---- the three-way verify ----

def test_a_valid_credential_verifies(credential, key):
    r = client.post("/v1/credentials/verify", json={"credential": credential["credential"]}, headers=auth(key))
    body = r.json()
    assert body["valid"] is True
    assert body["trust_level"] == credential["trust_level"]
    assert body["claims"]["full_name"]
    assert body["subject"].startswith("urn:veritas:subject:")


def test_a_tampered_credential_does_not_verify(credential, key):
    import base64
    import json

    header, payload, signature = credential["credential"].split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["credentialSubject"]["full_name"] = "Someone Else"
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")

    r = client.post("/v1/credentials/verify", json={"credential": f"{header}.{forged}.{signature}"}, headers=auth(key))
    assert r.json() == {"valid": False, "reason": "bad_signature"}


def test_a_revoked_credential_does_not_verify_through_the_status_list(credential, key):
    """The endpoint reads the bit out of the published list, not the `revoked`
    column — the same computation an outside verifier performs."""
    r = client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(key))
    assert r.status_code == 200 and r.json()["revoked"] is True

    index = store().get("credentials", credential["vc_id"])["status_list_index"]
    assert status.is_set(status.revoked_bits(status.list_id_for(index)), index, status.list_id_for(index))

    r = client.post("/v1/credentials/verify", json={"credential": credential["credential"]}, headers=auth(key))
    assert r.json() == {"valid": False, "reason": "revoked"}


# ---- presentations: one verifier, once (G6.T1) ----

def _wallet(key: str) -> tuple[str, object]:
    """A credential with a passkey bound to it -> (vc_id, the authenticator)."""
    from tests.test_vc_wallet import Authenticator

    r = client.post("/v1/sessions", json={"level": LEVEL, "reference": "vp"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})

    start = client.post("/j/credential/challenge", json={"token": token}).json()
    device = Authenticator()
    bound = client.post("/j/credential/passkey", json={
        "token": token, "challenge": start["challenge"],
        "client_data_json": device.client_data(start["challenge"], kind="webauthn.create"),
        "public_key": device.public_key(), "credential_id": "cred-vp",
    })
    assert bound.status_code == 200, bound.text
    return start["vc_id"], device


def _ask(k: str) -> str:
    """The verifier's half: who is asking, and their nonce."""
    r = client.post("/v1/credentials/presentation-request", headers=auth(k))
    assert r.status_code == 201, r.text
    return r.json()["request"]


def _show(vc_id: str, device, claims: list[str], request: str) -> str:
    challenge = client.post("/w/challenge", json={"vc_id": vc_id}).json()["challenge"]
    r = client.post("/w/present", json={
        "vc_id": vc_id, **device.assertion(challenge), "claims": claims, "request": request,
    })
    assert r.status_code == 200, r.text
    return r.json()["presentation"]


def test_a_presentation_verifies_for_the_verifier_it_was_addressed_to(key):
    vc_id, device = _wallet(key)
    presentation = _show(vc_id, device, ["full_name"], _ask(key))
    body = client.post("/v1/credentials/verify", json={"credential": presentation}, headers=auth(key)).json()
    assert body["valid"] is True
    assert body["claims"]["full_name"]
    assert body["credential_id"] == vc_id
    assert body["presented_to"] == CUS
    assert body["trust_level"] == 3


def test_a_presentation_relayed_to_a_second_verifier_is_refused(key):
    """T-PR-1, first half. A verifier who receives a presentation must not be
    able to turn around and present it as if they were the holder."""
    store().put("customers", "cus_relay", {"name": "Relay"})
    relay = mint_key("cus_relay", live=False, scopes=["credentials"])

    vc_id, device = _wallet(key)
    presentation = _show(vc_id, device, ["full_name"], _ask(key))
    body = client.post("/v1/credentials/verify", json={"credential": presentation}, headers=auth(relay)).json()
    assert body == {"valid": False, "reason": "wrong_audience"}


def test_a_presentation_cannot_be_shown_to_the_right_verifier_twice(key):
    """T-PR-1, second half. An audience alone still lets the verifier it names
    replay it into a second session; spending the nonce is what closes that."""
    vc_id, device = _wallet(key)
    presentation = _show(vc_id, device, ["full_name"], _ask(key))

    first = client.post("/v1/credentials/verify", json={"credential": presentation}, headers=auth(key)).json()
    assert first["valid"] is True
    second = client.post("/v1/credentials/verify", json={"credential": presentation}, headers=auth(key)).json()
    assert second == {"valid": False, "reason": "replayed"}


def test_a_fresh_request_lets_the_same_holder_present_again(key):
    """Spending a nonce must not brick the credential — a second sitting with a
    second request is the ordinary case."""
    vc_id, device = _wallet(key)
    _show(vc_id, device, ["full_name"], _ask(key))
    again = _show(vc_id, device, ["full_name"], _ask(key))
    body = client.post("/v1/credentials/verify", json={"credential": again}, headers=auth(key)).json()
    assert body["valid"] is True


def test_a_presentation_of_a_revoked_credential_is_refused(key):
    """The presentation is unexpired and correctly addressed; what is gone is
    the credential behind it, which the token cannot say for itself."""
    vc_id, device = _wallet(key)
    presentation = _show(vc_id, device, ["full_name"], _ask(key))
    assert client.patch(f"/v1/credentials/{vc_id}/revoke", headers=auth(key)).status_code == 200

    body = client.post("/v1/credentials/verify", json={"credential": presentation}, headers=auth(key)).json()
    assert body == {"valid": False, "reason": "revoked"}


# ---- the volume signal a key compromise would show up in (G6.T4) ----

def test_revoking_twice_only_counts_once(credential, key, capsys):
    """The endpoint is idempotent, so a retrying client would otherwise be able
    to fake the mass-revocation alert from a single credential."""
    import json

    client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(key))
    client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(key))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()
             if line.startswith("{") and '"vc_volume"' in line]
    assert [line["vc_event"] for line in lines] == ["revoked"]


# ---- the published list ----

def test_the_status_list_is_publicly_fetchable():
    """No key. A verifier who has never met us must be able to read it, and
    asking for one would tell us who is checking whom."""
    r = client.get("/v1/credentials/status/0")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vc+jwt")
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.text.count(".") == 2  # a compact JWS, not JSON


def test_the_status_list_is_a_signed_credential():
    from app.vc.keys import verify as verify_token

    payload = verify_token(client.get("/v1/credentials/status/0").text, typ=status.TYP)
    assert payload["type"] == ["VerifiableCredential", "BitstringStatusListCredential"]
    subject = payload["credentialSubject"]
    assert subject["type"] == "BitstringStatusList"
    assert subject["statusPurpose"] == "revocation"
    # Multibase base64url, and the spec's minimum size once inflated.
    assert subject["encodedList"].startswith("u")
    assert len(status.decode(subject["encodedList"])) == status.CAPACITY // 8


def test_the_encoding_is_most_significant_bit_first():
    """The one detail an independent implementation gets wrong. Index 0 is the
    top bit of byte 0, not the bottom one."""
    bits = status.decode(status.encode([0], 0))
    assert bits[0] == 0x80
    assert status.decode(status.encode([7], 0))[0] == 0x01
    assert status.decode(status.encode([8], 0))[1] == 0x80
    assert status.is_set(bits, 0) and not status.is_set(bits, 1)


def test_the_same_revocation_set_encodes_identically():
    """A list that changes bytes on every fetch is a list nothing can cache."""
    assert status.encode([3, 9], 0) == status.encode([9, 3], 0)


def test_a_credential_points_at_its_own_bit(credential):
    from app.vc.keys import verify as verify_token
    from app.vc.issue import TYP

    entry = verify_token(credential["credential"], typ=TYP)["credentialStatus"]
    assert entry["type"] == "BitstringStatusListEntry"
    assert entry["statusPurpose"] == "revocation"
    index = store().get("credentials", credential["vc_id"])["status_list_index"]
    assert entry["statusListIndex"] == str(index)
    assert entry["statusListCredential"].endswith(f"/v1/credentials/status/{status.list_id_for(index)}")


# ---- scope and tenancy ----

def test_a_key_without_the_credentials_scope_is_refused(credential, sessionless_key):
    for call in (
        lambda: client.get(f"/v1/credentials/{credential['vc_id']}", headers=auth(sessionless_key)),
        lambda: client.post("/v1/credentials/verify", json={"credential": "x"}, headers=auth(sessionless_key)),
        lambda: client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(sessionless_key)),
        lambda: client.post("/v1/credentials/issue", json={"session_id": "vs_x"}, headers=auth(sessionless_key)),
    ):
        r = call()
        assert r.status_code == 403, r.text
        assert r.json()["error"]["code"] == "insufficient_scope"


def test_another_tenants_credential_is_not_found_rather_than_forbidden(credential):
    """An id must not be probeable across accounts: 403 would confirm it exists."""
    store().put("customers", "cus_other", {"name": "Other"})
    other = mint_key("cus_other", live=False, scopes=["credentials"])
    r = client.get(f"/v1/credentials/{credential['vc_id']}", headers=auth(other))
    assert r.status_code == 404


# ---- manual issuance ----

def test_manual_issuance_covers_a_session_the_hook_missed(key):
    """The retry door: a level that was not issuing when the session was
    decided. Calling this is the decision, so the gate is not consulted."""
    store().put("levels", "lv_quiet", {
        "id": "lv_quiet", "customer_id": CUS, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_quiet", "reference": "manual"}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})
    assert store().get("sessions", sid).get("credential_issued") is None

    r = client.post("/v1/credentials/issue", json={"session_id": sid}, headers=auth(key))
    assert r.status_code == 201, r.text
    assert store().get("sessions", sid)["credential_issued"] == r.json()["vc_id"]

    # Asking twice is the same fact, not a second credential.
    again = client.post("/v1/credentials/issue", json={"session_id": sid}, headers=auth(key))
    assert again.status_code == 201 and again.json()["vc_id"] == r.json()["vc_id"]


def test_a_session_that_is_not_approved_cannot_be_credentialed(key):
    r = client.post("/v1/sessions", json={"level": LEVEL, "reference": "pending"}, headers=auth(key))
    sid = r.json()["id"]
    r = client.post("/v1/credentials/issue", json={"session_id": sid}, headers=auth(key))
    assert r.status_code == 409 and r.json()["error"]["code"] == "bad_state"


# ---- revocation and erasure ----

def test_revoking_twice_keeps_the_original_moment(credential, key):
    first = client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(key)).json()
    second = client.patch(f"/v1/credentials/{credential['vc_id']}/revoke", headers=auth(key)).json()
    assert first["revoked_at"] == second["revoked_at"]


def test_erasing_a_session_drops_our_copy_of_the_credential_claims(key):
    sid = _approved(key, "erase-me")
    vc_id = store().get("sessions", sid)["credential_issued"]
    token = store().get("credentials", vc_id)["payload_jwt"]
    assert store().get("credentials", vc_id)["claims"]

    assert client.delete(f"/v1/sessions/{sid}/data", headers=auth(key)).status_code == 202
    record = store().get("credentials", vc_id)
    assert record["claims"] == {} and record["payload_jwt"] == ""
    # The shell still answers the question a verifier asks it.
    assert record["status_list_index"] is not None and record["revoked"] is False
    # And the holder's own token still verifies: a signature is checked against
    # the token, never against our copy of the claims.
    assert client.post("/v1/credentials/verify", json={"credential": token}, headers=auth(key)).json()["valid"] is True
