"""G6.5 — a verification anchored on a credential the applicant already holds.

The trade under test: the credential removes the document leg, never the human
one. A fresh selfie that does not match the credential's biometric binding must
not approve, and what the presenting tenant learns is the holder's choice.
"""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import state  # noqa: E402
from app.auth import mint_key  # noqa: E402
from app.db import store  # noqa: E402
from app.main import app  # noqa: E402
from app.pipeline import _face_run  # noqa: E402
from app.vc import fastpass  # noqa: E402

client = TestClient(app)
ISSUER, PRESENTER = "cus_issuer", "cus_presenter"


@pytest.fixture(scope="module")
def keys() -> dict:
    for cid in (ISSUER, PRESENTER):
        store().put("customers", cid, {"name": cid})
    store().put("levels", "lv_issue", {
        "id": "lv_issue", "customer_id": ISSUER, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
        "issue_credential": True, "credential_claims": ["full_name", "date_of_birth", "id_number"],
    })
    store().put("levels", "lv_pass", {
        "id": "lv_pass", "customer_id": PRESENTER, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    return {
        "issuer": mint_key(ISSUER, live=False, scopes=["sessions", "credentials"]),
        "presenter": mint_key(PRESENTER, live=False, scopes=["sessions", "credentials"]),
    }


def auth(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


def _earn_credential(key: str, reference: str, *, level: str = "lv_issue") -> dict:
    """A full verification at the issuing tenant, which is where a credential
    comes from. Nothing is planted: the sandbox stores its own face template
    (pipeline.SANDBOX_EMBED), so the credential earns trust level 3 the same
    way a real one does."""
    r = client.post("/v1/sessions", json={"level": level, "reference": reference}, headers=auth(key))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})
    doc = store().get("sessions", sid)
    assert doc["status"] == state.APPROVED
    return client.get(f"/v1/credentials/{doc['credential_issued']}", headers=auth(key)).json()


@pytest.fixture(scope="module")
def credential(keys) -> dict:
    return _earn_credential(keys["issuer"], "issuing-1")


def _fast_pass(key: str, credential_jwt: str, reference: str):
    return client.post(
        "/v1/sessions",
        json={"level": "lv_pass", "reference": reference, "mode": "fast_pass", "credential": credential_jwt},
        headers=auth(key),
    )


# ---- the abbreviated journey ----

def test_a_valid_credential_opens_a_selfie_only_session(keys, credential):
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-1")
    assert r.status_code == 201, r.text
    assert r.json()["mode"] == "fast_pass"
    token = r.json()["url"].rsplit("/s/", 1)[1]

    boot = client.get(f"/j/session?token={token}").json()
    assert boot["mode"] == "fast_pass"
    # No document leg: the credential is what replaces it.
    assert boot["steps"] == ["disclose", "face"]
    assert boot["disclosure"] == ["date_of_birth", "full_name", "id_number"]


def test_a_matching_selfie_approves_after_one_step(keys, credential):
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-ok")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})
    assert store().get("sessions", sid)["status"] == state.FACE_PENDING

    assert client.post("/j/face", json={"token": token}).json()["status"] == state.APPROVED
    doc = store().get("sessions", sid)
    # One selfie, no document ever uploaded.
    assert doc["extraction"]["path"] == "credential"
    assert set(doc["extraction"]["fields"]) == {"full_name"}


# ---- escalation to an active challenge (G6.T7 / T-FP-2) ----

class _Face:
    """The face service's half, recording whether a burst was scored under a
    prompt — a cosmetic prompt whose burst is thrown away is exactly the bug
    these tests exist to prevent."""

    def __init__(self, embed, liveness=0.97):
        self.embed, self.liveness, self.prompts = embed, liveness, []

    def liveness_match(self, _sid, _frames, challenge=None):
        self.prompts.append(challenge)
        scores = {"liveness": self.liveness, "match": 0.0, "liveness_mode": "passive", "embed": self.embed}
        if challenge:
            scores |= {"liveness_mode": "active", "challenge": {"ok": True, "observed": challenge, "issue": None}}
        return scores


def _live_fast_pass(keys, credential, reference, **session):
    """A fast pass through disclosure, flipped live and parked in DECIDING so
    _face_run can be driven directly."""
    r = _fast_pass(keys["presenter"], credential["credential"], reference)
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": []})
    store().update_session(sid, lambda d: {**d, "status": state.DECIDING, **session})
    return sid


def test_a_borderline_passive_score_escalates_and_the_turn_is_scored(keys, credential, monkeypatch):
    """A fast pass faced one passive check. Someone who steals a credential and
    has a photo of its holder is exactly the attacker that favours."""
    sid = _live_fast_pass(keys, credential, "fastpass-borderline")
    face = _Face([1.0, 0.0, 0.0, 0.0], liveness=0.60)
    monkeypatch.setattr("app.pipeline.face_client", lambda: face)

    out = _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert out["status"] == "challenge" and out["prompt"] in ("turn_left", "turn_right")
    assert store().get("sessions", sid)["status"] == state.FACE_PENDING

    # The second burst must be scored against the prompt it was captured
    # under, or the prompt was theatre.
    store().update_session(sid, lambda d: {**d, "status": state.DECIDING})
    _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert face.prompts == [None, out["prompt"]]
    assert store().get("sessions", sid)["face"]["liveness_mode"] == "active"
    assert store().get("sessions", sid)["status"] == state.APPROVED


def test_an_elevated_risk_score_escalates_a_clean_fast_pass(keys, credential, monkeypatch):
    """The passive score is fine and the face matches; what is off is the
    circumstances. One prompt is cheaper than a human and cheaper than letting
    it through."""
    sid = _live_fast_pass(keys, credential, "fastpass-risky", signals={"webdriver": True})
    monkeypatch.setattr("app.pipeline.face_client", lambda: _Face([1.0, 0.0, 0.0, 0.0]))

    out = _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert out["status"] == "challenge"
    assert out["reason"] == "fast_pass_risk"
    assert any(e.get("type") == "liveness_challenge" for e in store().events(sid))


def test_a_clean_fast_pass_still_completes_in_one_selfie(keys, credential, monkeypatch):
    """The whole point of the flow is being short. Escalation has to be the
    exception, not a second hurdle everyone clears."""
    sid = _live_fast_pass(keys, credential, "fastpass-clean")
    face = _Face([1.0, 0.0, 0.0, 0.0])
    monkeypatch.setattr("app.pipeline.face_client", lambda: face)

    assert _face_run({**store().get("sessions", sid), "live": True}, 8, True)["status"] == state.APPROVED
    assert face.prompts == [None]
    assert store().get("sessions", sid).get("face_challenge") is None
    assert not any(e.get("type") == "liveness_challenge" for e in store().events(sid))


def test_a_mismatched_selfie_declines_rather_than_earning_a_retry(keys, credential, monkeypatch):
    """A mismatch is a reading of the very evidence a prompt would gather
    again, so escalating on it would be circular. A clear mismatch is a
    decision, not a doubt."""
    sid = _live_fast_pass(keys, credential, "fastpass-wrongface")
    monkeypatch.setattr("app.pipeline.face_client", lambda: _Face([0.0, 1.0, 0.0, 0.0]))

    _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert store().get("sessions", sid)["status"] == state.DECLINED


def test_the_escalation_threshold_comes_from_level_config(keys, credential, monkeypatch):
    """Not from code. A customer whose traffic is all datacentre IPs has to be
    able to raise it without a deploy, and a stricter one to lower it."""
    strict = {"id": "lv_pass_strict", "customer_id": PRESENTER, "documents": ["bd_nid_smart"],
              "steps": ["document", "face"], "thresholds": {"fast_pass_challenge_risk": 0.05},
              "auto_approve": True}
    store().put("levels", "lv_pass_strict", strict)
    monkeypatch.setattr("app.pipeline.face_client", lambda: _Face([1.0, 0.0, 0.0, 0.0]))

    # A VPN alone weighs 0.15 — under the default 0.30, over a strict 0.05.
    relaxed = _live_fast_pass(keys, credential, "fastpass-vpn", signals={"network": {"is_vpn": True}})
    assert _face_run({**store().get("sessions", relaxed), "live": True}, 8, True)["status"] == state.APPROVED

    tight = _live_fast_pass(keys, credential, "fastpass-vpn-strict", signals={"network": {"is_vpn": True}})
    # The snapshot is frozen at session creation, so swap it the way a session
    # created under the strict level would have been.
    store().update_session(tight, lambda d: {**d, "level_snapshot": strict})
    assert _face_run({**store().get("sessions", tight), "live": True}, 8, True)["status"] == "challenge"


def test_a_mismatched_selfie_does_not_approve(keys, credential):
    """The sandbox fixture vocabulary: a reference carrying "decline" scores a
    mismatch, which is the whole question a fast pass turns on."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-decline")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})
    client.post("/j/face", json={"token": token})

    doc = store().get("sessions", sid)
    assert doc["status"] in (state.DECLINED, state.REVIEW)
    assert doc["status"] != state.APPROVED


def test_the_live_match_is_scored_against_the_credentials_binding(keys, credential, monkeypatch):
    """The real anchor path, which the sandbox fixtures above cannot reach: the
    fresh selfie's embedding is scored against the template behind the
    credential, and a different face fails."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-live")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": []})

    class _Face:
        def __init__(self, embed):
            self.embed = embed

        def liveness_match(self, *a, **k):
            return {"liveness": 0.97, "match": 0.0, "liveness_mode": "passive", "embed": self.embed}

    def run_with(embed):
        monkeypatch.setattr("app.pipeline.face_client", lambda: _Face(embed))
        doc = {**store().get("sessions", sid), "live": True}
        return _face_run(doc, 8, True)

    # The same face as the credential's binding.
    store().update_session(sid, lambda d: {**d, "status": state.DECIDING})
    run_with([1.0, 0.0, 0.0, 0.0])
    assert store().get("sessions", sid)["face"]["fast_pass_match"] == 1.0
    assert store().get("sessions", sid)["status"] == state.APPROVED

    # A different face, on a fresh session.
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-live-2")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": []})
    store().update_session(sid, lambda d: {**d, "status": state.DECIDING})
    monkeypatch.setattr("app.pipeline.face_client", lambda: _Face([0.0, 1.0, 0.0, 0.0]))
    _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert store().get("sessions", sid)["face"]["fast_pass_match"] == 0.0
    assert store().get("sessions", sid)["status"] == state.DECLINED


def test_an_unusable_embedding_fails_the_match_rather_than_passing_it(keys, credential, monkeypatch):
    """Absence of evidence cannot be evidence here: this match is the only
    identity check the session has."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-noembed")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": []})
    store().update_session(sid, lambda d: {**d, "status": state.DECIDING})

    class _Face:
        def liveness_match(self, *a, **k):
            return {"liveness": 0.97, "match": 0.99, "liveness_mode": "passive"}  # no embed

    monkeypatch.setattr("app.pipeline.face_client", lambda: _Face())
    _face_run({**store().get("sessions", sid), "live": True}, 8, True)
    assert store().get("sessions", sid)["face"]["match"] == 0.0
    assert store().get("sessions", sid)["status"] != state.APPROVED


# ---- selective disclosure ----

def test_only_the_chosen_claims_reach_the_tenant(keys, credential):
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-narrow")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    shared = client.post("/j/disclose", json={"token": token, "claims": ["full_name"]}).json()
    assert shared["shared"] == ["full_name"]
    client.post("/j/face", json={"token": token})

    result = client.get(f"/v1/sessions/{sid}/result", headers=auth(keys["presenter"])).json()
    fields = result["document"]["fields"]
    assert set(fields) == {"full_name"}
    # The credential carried a date of birth and a document number. The holder
    # withheld both, so the presenting tenant never sees them.
    assert "date_of_birth" not in str(result) and "id_number" not in str(result)
    assert result["mode"] == "fast_pass"


def test_sharing_nothing_is_a_real_choice(keys, credential):
    """The tenant still learns a previously verified person is on the other
    end, which is sometimes the entire question."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-none")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    assert client.post("/j/disclose", json={"token": token, "claims": []}).status_code == 200
    client.post("/j/face", json={"token": token})
    assert store().get("sessions", sid)["status"] == state.APPROVED
    assert store().get("sessions", sid)["extraction"]["fields"] == {}


def test_a_claim_the_credential_does_not_carry_is_refused(keys, credential):
    """Silently dropping it would let a tenant believe they asked for a field
    and were given nothing."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-bogus")
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    bad = client.post("/j/disclose", json={"token": token, "claims": ["salary"]})
    assert bad.status_code == 400 and "salary" in bad.json()["error"]["message"]


def test_the_biometric_comparison_leaves_its_own_consent_record(keys, credential):
    """T-FP-1. The holder consents to which claims travel; nobody was asking
    about, or recording, the comparison against a face template from an earlier
    verification. Under a biometric regime that is the reading that matters
    more, and "we did it and can prove they agreed" needs both halves."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-bioconsent")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": []})

    event = next(e for e in store().events(sid) if e.get("type") == "biometric_consent")
    assert event["text_version"] == "v1"
    # Withholding every claim must not withhold this: the comparison happens
    # either way, so the record of agreeing to it has to exist either way.
    assert any(e.get("type") == "disclosure" and e["claims"] == [] for e in store().events(sid))


def test_the_biometric_consent_record_names_nothing_about_the_anchor(keys, credential):
    """T-FP-4 is the trap here. The presenting tenant reads this event stream,
    and the session the template came from is a commercial relationship the
    holder never disclosed to them."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-bioconsent-2")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})

    fast = store().get("sessions", sid)["fast_pass"]
    event = next(e for e in store().events(sid) if e.get("type") == "biometric_consent")
    assert fast["anchor_session"] not in str(event)
    assert fast["subject_id"] not in str(event)


def test_the_withheld_claims_are_on_the_audit_trail(keys, credential):
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-trail")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})
    event = next(e for e in store().events(sid) if e.get("type") == "disclosure")
    assert event["claims"] == ["full_name"]
    assert event["withheld"] == ["date_of_birth", "id_number"]


# ---- metering and webhooks ----

def test_a_fast_pass_is_metered_apart_and_only_when_live(keys, credential):
    """Its own counter, its own price — on live traffic only, and only once.

    The sandbox half is the point of the second assertion: those two counters
    are exactly what the nightly job reports to Stripe, so a test-key fast pass
    moving them is an invoice line for work nobody did.

    `sessions_created` staying still is #215: each counter carries its own
    Stripe price, so a fast pass that moved both would be billed as a fast pass
    *and* as the full verification it exists to be cheaper than.

    A live credential cannot be earned here (a live journey needs the real face
    service), so the registry row is flipped for the live half and put back:
    that row's `live` is the one field `present()` weighs against the key's
    environment.
    """
    import time

    month = time.strftime("%Y%m")
    before = store().get("usage", f"{PRESENTER}_{month}") or {}
    _fast_pass(keys["presenter"], credential["credential"], "fastpass-meter-sandbox")
    assert (store().get("usage", f"{PRESENTER}_{month}") or {}) == before

    record = store().get("credentials", credential["vc_id"])
    store().put("credentials", credential["vc_id"], {**record, "live": True})
    try:
        live_key = mint_key(PRESENTER, live=True, scopes=["sessions", "credentials"])
        r = _fast_pass(live_key, credential["credential"], "fastpass-meter-live")
        assert r.status_code == 201, r.text
    finally:
        store().put("credentials", credential["vc_id"], record)
    after = store().get("usage", f"{PRESENTER}_{month}")
    assert after["fast_pass_sessions"] == before.get("fast_pass_sessions", 0) + 1
    assert after.get("sessions_created", 0) == before.get("sessions_created", 0)


def test_the_webhook_payload_marks_the_mode(keys, credential):
    store().put("webhookConfig", f"{PRESENTER}_test", {"url": "https://x.example/h", "events": [], "secret": "s"})
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-hook")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})
    client.post("/j/face", json={"token": token})

    events = [
        e for e in store().list_by_customer("events", PRESENTER)
        if e["data"].get("session_id") == sid
    ]
    assert events, "no webhook events for this session"
    assert all(e["data"]["mode"] == "fast_pass" for e in events)


def test_a_full_verification_carries_no_mode(keys):
    """The marker exists to tell the two apart, so it must not appear on the
    kind that has always been the default."""
    from app.pipeline import thin

    assert "mode" not in thin({"id": "vs_x", "reference": "r", "status": "approved"})


# ---- what a credential has to be to open this door ----

@pytest.mark.parametrize("mangle,code", [
    (lambda t: t[:-4] + "AAAA", "credential_invalid"),
    (lambda t: "not.a.token", "credential_invalid"),
])
def test_a_credential_we_did_not_sign_is_refused(keys, credential, mangle, code):
    r = _fast_pass(keys["presenter"], mangle(credential["credential"]), "fastpass-bad")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == code


def test_a_revoked_credential_is_refused(keys):
    doomed = _earn_credential(keys["issuer"], "issuing-revoked")
    client.patch(f"/v1/credentials/{doomed['vc_id']}/revoke", headers=auth(keys["issuer"]))
    r = _fast_pass(keys["presenter"], doomed["credential"], "fastpass-revoked")
    assert r.status_code == 400 and r.json()["error"]["code"] == "credential_revoked"


def test_a_credential_without_a_biometric_binding_is_refused(keys):
    """Trust level 2 has no template on file, so there is nothing for a selfie
    to be matched against. This is what the ladder is for. A session that
    decided without storing a template — a degraded face leg — is how a level-2
    credential arises."""
    store().put("levels", "lv_quiet_issue", {
        "id": "lv_quiet_issue", "customer_id": ISSUER, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    r = client.post("/v1/sessions", json={"level": "lv_quiet_issue", "reference": "issuing-unbound"},
                    headers=auth(keys["issuer"]))
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    for kind in ("doc-front", "doc-back"):
        client.post("/j/upload-url", json={"token": token, "kind": kind, "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token, "edits": {}})
    client.post("/j/face", json={"token": token})
    store().update_session(sid, lambda d: {**d, "face_embed": None})
    unbound = client.post("/v1/credentials/issue", json={"session_id": sid},
                          headers=auth(keys["issuer"])).json()

    assert store().get("credentials", unbound["vc_id"])["trust_level"] == 2
    r = _fast_pass(keys["presenter"], unbound["credential"], "fastpass-unbound")
    assert r.status_code == 400 and r.json()["error"]["code"] == "credential_not_bound"


def test_a_binding_that_has_been_erased_is_refused(keys):
    """The credential is still a true statement; nothing here can check a live
    face against it any more."""
    orphan = _earn_credential(keys["issuer"], "issuing-erased")
    anchor = store().get("credentials", orphan["vc_id"])["session_id"]
    store().update_session(anchor, lambda d: {**d, "face_embed": None})
    r = _fast_pass(keys["presenter"], orphan["credential"], "fastpass-erased")
    assert r.status_code == 400 and r.json()["error"]["code"] == "credential_binding_unavailable"


def test_fast_pass_without_a_credential_is_refused(keys):
    r = client.post("/v1/sessions", json={"level": "lv_pass", "reference": "x", "mode": "fast_pass"},
                    headers=auth(keys["presenter"]))
    assert r.status_code == 400


def test_an_unknown_mode_is_refused(keys):
    r = client.post("/v1/sessions", json={"level": "lv_pass", "reference": "x", "mode": "teleport"},
                    headers=auth(keys["presenter"]))
    assert r.status_code == 400


def test_the_anchor_session_never_leaves_the_server(keys, credential):
    """Cross-tenant is the point; one-way is the design. The presenting tenant
    learns whether the face matched, not whose verification it matched."""
    r = _fast_pass(keys["presenter"], credential["credential"], "fastpass-opaque")
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    anchor = store().get("sessions", sid)["fast_pass"]["anchor_session"]
    client.post("/j/consent", json={"token": token})
    client.post("/j/disclose", json={"token": token, "claims": ["full_name"]})
    client.post("/j/face", json={"token": token})

    surfaces = [
        client.get(f"/v1/sessions/{sid}/result", headers=auth(keys["presenter"])).text,
        client.get(f"/j/session?token={token}").text,
    ]
    for body in surfaces:
        assert anchor not in body
        assert ISSUER not in body


def test_the_mode_helper_reads_the_column_not_a_second_flag():
    assert fastpass.mode_of({}) == "full"
    assert fastpass.mode_of({"fast_pass": {"vc_id": "vc_1"}}) == "fast_pass"
