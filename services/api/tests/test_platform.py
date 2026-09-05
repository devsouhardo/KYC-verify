"""Coverage for the platform surface beyond the core journey: MRZ checksums,
webhook config guards, erasure tombstones, sandbox fixtures, reviewer
decisions."""

import os
import time

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app import mrz
from app.auth import mint_key
from app.db import store
from app.main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90})
    store().put("levels", "lv_p", {
        "id": "lv_p", "customer_id": "cus_p", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    store().put("webhookConfig", "cus_p", {"url": "https://acme.example/h", "secret": "whsec_p"})
    return mint_key("cus_p", live=False)


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def _run_journey(key: str, reference: str) -> tuple[str, dict]:
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": reference}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    sid = r.json()["id"]
    client.post("/j/consent", json={"token": token})
    ex = client.post("/j/extract", json={"token": token}).json()
    if ex["status"] != "face_pending":
        return sid, ex
    client.post("/j/confirm", json={"token": token})
    return sid, client.post("/j/face", json={"token": token}).json()


def test_mrz_td3_roundtrip():
    # Build a TD3 with self-consistent check digits, then parse it.
    doc_no, dob, exp = "L898902C3", "740812", "120415"
    l1 = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
    l2 = (
        doc_no + mrz.check_digit(doc_no) + "UTO"
        + dob + mrz.check_digit(dob) + "F"
        + exp + mrz.check_digit(exp) + "ZE184226B<<<<<1"
    )
    l2 = l2 + mrz.check_digit(l2[0:10] + l2[13:20] + l2[21:43]) if len(l2) == 43 else l2
    parsed = mrz.parse(l1 + "\n" + l2[:44])
    assert parsed is not None
    assert parsed["checks"]["mrz_checksum"] == "pass"
    assert parsed["fields"]["id_number"] == "L898902C3"
    assert parsed["fields"]["date_of_birth"] == "1974-08-12"
    assert parsed["fields"]["full_name"] == "ANNA MARIA ERIKSSON"
    # Corrupt one digit of the document number: checksum must fail.
    bad = parsed and mrz.parse(l1 + "\n" + ("L898902C4" + l2[9:])[:44])
    assert bad["checks"]["mrz_checksum"] == "fail"


def test_cross_zone_script_compatibility():
    m = {"id_number": "1990123456789", "date_of_birth": "1990-01-31"}
    ok = {"id_number": {"value": "1990123456789"}, "name_bn": {"value": "মোঃ নাম"}}
    assert mrz.cross_zone(m, ok) == "pass"  # Bangla field never compared
    assert mrz.cross_zone(m, {"id_number": {"value": "999"}}) == "fail"
    assert mrz.cross_zone({}, ok) == "not_applicable"


def test_webhook_config_guards(key):
    r = client.patch("/v1/webhook", json={"url": "http://acme.example/h"}, headers=auth(key))
    assert r.status_code == 400
    r = client.patch("/v1/webhook", json={"url": "https://127.0.0.1/h"}, headers=auth(key))
    assert r.status_code == 400  # SSRF: loopback rejected
    r = client.patch("/v1/webhook", json={"url": "https://acme.example/hooks"}, headers=auth(key))
    # acme.example does not resolve -> 400; a resolving public host -> 200 with secret
    assert r.status_code in (200, 400)


def test_sandbox_fixtures(key):
    assert _run_journey(key, "user-decline-1")[1]["status"] == "declined"
    assert _run_journey(key, "user-review-1")[1]["status"] == "review"
    sid, out = _run_journey(key, "user-wrongdoc-1")
    assert out["reason"] == "wrong_document"


def test_reviewer_resolves_review(key):
    sid, out = _run_journey(key, "user-review-2")
    assert out["status"] == "review"
    r = client.post(f"/d/sessions/{sid}/decision", json={"outcome": "approved", "note": "checked manually"},
                    headers={"X-Dev-Customer": "cus_p"})
    assert r.json()["status"] == "approved", r.text
    result = client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).json()
    assert result["decision"]["decided_by"] == "reviewer"
    outbox = store()._data.get("outbox", {})
    assert any("review.resolved" in o["body"] for o in outbox.values())


def test_erasure_tombstone(key):
    sid, out = _run_journey(key, "user-erase-1")
    assert out["status"] == "approved"
    r = client.delete(f"/v1/sessions/{sid}/data", headers=auth(key))
    assert r.status_code == 202
    doc = store().get("sessions", sid)
    assert doc["erased"] is True
    assert "extraction" not in doc          # PII gone
    assert doc["decision"]["outcome"] == "approved"  # audit outcome survives
    # Result endpoint still answers, without PII.
    result = client.get(f"/v1/sessions/{sid}/result", headers=auth(key)).json()
    assert result["document"] == {}


def test_age_aware_decision_bands():
    from app.decisions import decide, portrait_age_years

    # Expiry 2028 on a 10-year NID => issued ~2018 => ~8 years old portrait.
    old_fields = {"expires": {"value": "2028-01-01", "confidence": 0.99, "edited": False},
                  "full_name": {"value": "X", "confidence": 0.99, "edited": False}}
    new_fields = {"expires": {"value": "2035-01-01", "confidence": 0.99, "edited": False},
                  "full_name": {"value": "X", "confidence": 0.99, "edited": False}}
    assert portrait_age_years(old_fields) > 7
    assert portrait_age_years(new_fields) < 7

    face = {"liveness": 0.95, "match": 0.42}  # below the 0.45 default
    checks = {"doc_expiry": "pass"}
    # New doc at 0.42: borderline -> review.
    outcome, reasons = decide({"fields": new_fields, "checks": checks}, face, {}, 0)
    assert outcome == "review" and "face_match_borderline" in reasons
    # Old doc at 0.42: within the relaxed old-doc band -> approved.
    outcome, reasons = decide({"fields": old_fields, "checks": checks}, face, {}, 0)
    assert outcome == "approved", reasons
    # Old doc below even the relaxed band: review with the old-doc reason.
    outcome, reasons = decide({"fields": old_fields, "checks": checks}, {"liveness": 0.95, "match": 0.30}, {}, 0)
    assert outcome == "review" and "old_document_portrait" in reasons
    # Decline floor never moves, old doc or not.
    outcome, _ = decide({"fields": old_fields, "checks": checks}, {"liveness": 0.95, "match": 0.15}, {}, 0)
    assert outcome == "declined"


def test_active_liveness_challenge_loop(key):
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "user-challenge-1"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    sid = r.json()["id"]
    client.post("/j/consent", json={"token": token})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    # Borderline passive liveness -> one randomized challenge, session back to face_pending.
    first = client.post("/j/face", json={"token": token}).json()
    assert first["status"] == "challenge"
    assert first["prompt"] in ("blink_twice", "turn_left", "turn_right")
    assert store().get("sessions", sid)["status"] == "face_pending"
    # Fresh burst after the challenge decides normally; no second challenge possible.
    second = client.post("/j/face", json={"token": token}).json()
    assert second["status"] == "approved"


def test_idempotency_key_replay_and_conflict(key):
    h = {**auth(key), "Idempotency-Key": "idem-abc-1"}
    body = {"level": "lv_p", "reference": "idem-user"}
    first = client.post("/v1/sessions", json=body, headers=h)
    second = client.post("/v1/sessions", json=body, headers=h)
    assert first.json()["id"] == second.json()["id"]  # replayed, not duplicated
    conflict = client.post("/v1/sessions", json={**body, "reference": "other"}, headers=h)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"


def test_rate_limit_headers_present(key):
    r = client.get("/v1/sessions", headers=auth(key))
    assert "ratelimit-remaining" in {k.lower() for k in r.headers}


def test_every_response_carries_hsts(key):
    """T-5 (#276): the header rides every response, not just the guarded /v1
    ones — /j and /d skip the rate limiter and used to skip this with it."""
    for r in (client.get("/v1/sessions", headers=auth(key)), client.get("/health"), client.post("/j/consent", json={"token": "nope"})):
        assert r.headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains; preload", r.url


def test_error_bodies_carry_doc_url(key):
    r = client.get("/v1/sessions/vs_nonexistent00", headers=auth(key))
    assert r.json()["error"]["doc_url"].startswith("https://pp.tuiber.com")


def test_environment_isolation(key):
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "env-user"}, headers=auth(key))
    sid = r.json()["id"]
    live_key = mint_key("cus_p", live=True)  # same customer, live env
    r = client.get(f"/v1/sessions/{sid}", headers=auth(live_key))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden_environment"


def test_redirect_allowlist(key):
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90, "redirect_domains": ["acme.example"]})
    ok = client.post("/v1/sessions", json={"level": "lv_p", "redirect_url": "https://app.acme.example/done"}, headers=auth(key))
    assert ok.status_code == 201
    bad = client.post("/v1/sessions", json={"level": "lv_p", "redirect_url": "https://evil.example/x"}, headers=auth(key))
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "redirect_domain_not_allowed"


def test_custom_domain_session_url(key):
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90, "custom_domain": "verify.acme.example"})
    r = client.post("/v1/sessions", json={"level": "lv_p"}, headers=auth(key))
    assert r.status_code == 201
    assert r.json()["url"].startswith("https://verify.acme.example/s/")


def test_no_custom_domain_uses_the_shared_default(key):
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90})
    r = client.post("/v1/sessions", json={"level": "lv_p"}, headers=auth(key))
    assert r.status_code == 201
    assert "verify.acme.example" not in r.json()["url"]


def test_monthly_cap_blocks(key):
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90, "monthly_cap": 1})
    import time as _t
    usage_key = f"cus_p_{_t.strftime('%Y%m')}"
    usage = store().get("usage", usage_key) or {}
    usage["sessions_created"] = 999
    store().put("usage", usage_key, usage)
    r = client.post("/v1/sessions", json={"level": "lv_p"}, headers=auth(mint_key("cus_p", live=True)))
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "usage_cap_exceeded"
    # Reset for other tests — the counter too, not just the cap. Since G7.3 a
    # tenant with no explicit monthly_cap gets its plan's default (starter =
    # 500), so leaving 999 sessions on the clock 429s every later test.
    store().put("customers", "cus_p", {"name": "Acme", "retentionDays": 90})
    usage["sessions_created"] = 0
    store().put("usage", usage_key, usage)


def test_abandon_fires_webhook(key):
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "quitter"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    out = client.post("/j/abandon", json={"token": token}).json()
    assert out["status"] == "abandoned_consent"
    outbox = store()._data.get("outbox", {})
    assert any("verification.abandoned" in o["body"] for o in outbox.values())


def test_event_filter_and_redeliver(key):
    store().put("webhookConfig", "cus_p", {"url": "https://acme.example/h", "secret": "s", "events": ["verification.completed"]})
    from app.webhooks import emit
    ev = emit("cus_p", "verification.started", {"session_id": "vs_x"}, live=False)
    assert store().get("outbox", ev["id"]) is None          # filtered out
    ev2 = emit("cus_p", "verification.completed", {"session_id": "vs_x"}, live=False)
    assert store().get("outbox", ev2["id"]) is not None     # wanted
    r = client.post(f"/v1/events/{ev2['id']}/redeliver", headers=auth(key))
    assert r.json()["redelivered"] is True
    store().put("webhookConfig", "cus_p", {"url": "https://acme.example/h", "secret": "whsec_p"})


def test_delivery_rechecks_host_against_rebinding(key, monkeypatch):
    """W-2 (#273): a host that passed the config-time check and now resolves
    to the metadata server is never posted to; a host that still resolves
    public is. deliver() shares set_webhook's check rather than trusting it."""
    import socket

    from app.webhooks import emit

    store().put("webhookConfig", "cus_p_test", {"url": "https://rebind.acme.example/h", "secret": "s"})
    answers = {"rebind.acme.example": "169.254.169.254"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", (answers[host], 0))])
    blocked = emit("cus_p", "verification.started", {"session_id": "vs_rb"}, live=False)
    assert store().get("events", blocked["id"]) is not None  # the log is still the source of truth
    assert store().get("outbox", blocked["id"]) is None      # but nothing was posted
    answers["rebind.acme.example"] = "93.184.216.34"
    ok = emit("cus_p", "verification.started", {"session_id": "vs_rb"}, live=False)
    assert store().get("outbox", ok["id"])["url"] == "https://rebind.acme.example/h"


def test_webhook_env_split(key):
    """Test and live keys deliver to independent endpoints; legacy single-doc
    config still works as the fallback for both."""
    from app.webhooks import emit

    store().put("webhookConfig", "cus_p_test", {"url": "https://acme.example/test", "secret": "s"})
    store().put("webhookConfig", "cus_p_live", {"url": "https://acme.example/live", "secret": "s"})
    ev_test = emit("cus_p", "verification.started", {"session_id": "vs_env"}, live=False)
    ev_live = emit("cus_p", "verification.started", {"session_id": "vs_env"}, live=True)
    assert store().get("outbox", ev_test["id"])["url"].endswith("/test")
    assert store().get("outbox", ev_live["id"])["url"].endswith("/live")
    # Event bodies tell the receiver which environment they came from.
    assert '"live": false' in store().get("outbox", ev_test["id"])["body"]


def test_key_scopes_enforced(key):
    """A sessions-only key creates sessions but cannot touch webhook config or
    erase data; legacy keys without a scopes field behave as full-access."""
    narrow = mint_key("cus_p", live=False, scopes=["sessions"])
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "scoped"}, headers=auth(narrow))
    assert r.status_code == 201
    assert client.get("/v1/webhook", headers=auth(narrow)).status_code == 403
    denied = client.delete(f"/v1/sessions/{r.json()['id']}/data", headers=auth(narrow))
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "insufficient_scope"
    assert client.get("/v1/webhook", headers=auth(key)).status_code == 200  # default key: full access


def test_settings_self_service(key):
    """Admin edits the redirect allowlist via /d/settings and it takes effect
    on session creation; bad hostnames are rejected."""
    h = {"X-Dev-Customer": "cus_p"}
    r = client.patch("/d/settings", json={"redirect_domains": ["app.acme.com"], "monthly_cap": None}, headers=h)
    assert r.status_code == 200 and r.json()["redirect_domains"] == ["app.acme.com"]
    assert client.patch("/d/settings", json={"redirect_domains": ["https://nope.com"]}, headers=h).status_code == 400
    assert client.patch("/d/settings", json={"monthly_cap": -1}, headers=h).status_code == 400
    assert client.patch("/d/settings", json={"review_sla_hours": 4}, headers=h).json()["review_sla_hours"] == 4
    assert client.patch("/d/settings", json={"review_sla_hours": 0}, headers=h).status_code == 400
    assert client.patch("/d/settings", json={"review_sla_hours": None}, headers=h).json()["review_sla_hours"] == 24
    ok = client.post("/v1/sessions", json={"level": "lv_p", "reference": "rd", "redirect_url": "https://app.acme.com/done"}, headers=auth(key))
    assert ok.status_code == 201
    bad = client.post("/v1/sessions", json={"level": "lv_p", "reference": "rd", "redirect_url": "https://evil.com/x"}, headers=auth(key))
    assert bad.status_code == 400
    client.patch("/d/settings", json={"redirect_domains": [], "monthly_cap": None}, headers=h)


def test_patch_level_thresholds_whitelisted(key):
    """G1.5: thresholds.quality_min / classify_min PATCH and persist; the
    PATCH body is still whitelisted by top-level key (golden rule: thresholds
    live in level config, not code)."""
    r = client.post("/v1/levels", json={"name": "strict", "documents": ["bd_nid_smart"]}, headers=auth(key))
    lid = r.json()["id"]

    r = client.patch(f"/v1/levels/{lid}", json={"thresholds": {"quality_min": 0.7, "classify_min": 0.65}}, headers=auth(key))
    assert r.status_code == 200
    assert r.json()["thresholds"] == {"quality_min": 0.7, "classify_min": 0.65}
    assert store().get("levels", lid)["thresholds"] == {"quality_min": 0.7, "classify_min": 0.65}

    r = client.patch(f"/v1/levels/{lid}", json={"not_a_real_field": True}, headers=auth(key))
    assert r.status_code == 200
    assert "not_a_real_field" not in r.json()
    assert "not_a_real_field" not in store().get("levels", lid)


def test_hosting_prefix_stripped(key):
    # Firebase Hosting forwards the /api prefix; both forms must work.
    assert client.get("/api/health").json()["ok"] is True
    r = client.get("/api/v1/sessions", headers=auth(key))
    assert r.status_code == 200


def test_local_upload_and_magic_bytes(key):
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "gui-user"}, headers=auth(key))
    token = r.json()["url"].rsplit("/s/", 1)[1]
    client.post("/j/consent", json={"token": token})
    up = client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"}).json()
    assert up["url"].startswith("/j/upload-local/")
    # Non-JPEG bytes are rejected by the magic-byte gate at extract.
    client.put(up["url"], content=b"GIF89a not a jpeg")
    out = client.post("/j/extract", json={"token": token}).json()
    assert out["reason"] == "unreadable"
    # Real JPEG magic passes through to the (stub) ladder.
    client.put(up["url"], content=b"\xff\xd8\xff\xe0fakejpegbody")
    out = client.post("/j/extract", json={"token": token}).json()
    assert out["status"] == "face_pending"


def test_dashboard_create_link_and_keys():
    h = {"X-Dev-Customer": "cus_p"}
    r = client.post("/d/sessions/create", json={"level": "lv_p", "reference": "from-dash"}, headers=h)
    assert r.status_code == 201 and "/s/" in r.json()["url"]
    r = client.post("/d/keys", json={"live": False}, headers=h)
    raw = r.json()["key"]; prefix = r.json()["prefix"]
    assert raw.startswith("vk_test_")
    assert any(k["prefix"] == prefix for k in client.get("/d/keys", headers=h).json()["data"])
    client.post(f"/d/keys/{prefix}/revoke", headers=h)
    assert client.get("/v1/sessions", headers={"Authorization": f"Bearer {raw}"}).status_code == 401


def test_dashboard_session_detail_includes_tamper_regions():
    tamper = {
        "probability": 0.95,
        "signals": {"splicing": 0.95},
        "regions": [{"kind": "splicing", "bbox": [80, 104, 87, 20], "score": 0.95}],
    }
    store().put("sessions", "vs_dashboard_tamper", {
        "id": "vs_dashboard_tamper",
        "customer_id": "cus_p",
        "level": "lv_p",
        "status": "review",
        "reference": "tampered-fixture",
        "extraction": {"fields": {}},
        "tamper": tamper,
        # A real session always has one; list_sessions sorts on it, and G10.7's
        # /d/sessions?status=review now enumerates every review-status session
        # in the store, this fixture included.
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })

    r = client.get("/d/sessions/vs_dashboard_tamper", headers={"X-Dev-Customer": "cus_p"})

    assert r.status_code == 200
    assert r.json()["tamper"] == tamper


def test_dashboard_lists_every_enabled_registry_document():
    """#251: the level editor offers what the registry enables, not a compiled-in
    four. Any role may read the catalogue; every enabled entry is there with
    the fields the editor labels and groups by, and nothing disabled leaks in."""
    from app import registry

    store().put("customers", "cus_catalogue", {"name": "Catalogue Co"})
    r = client.get("/d/documents", headers={"X-Dev-Customer": "cus_catalogue", "X-Dev-Role": "viewer"})
    assert r.status_code == 200
    rows = r.json()["data"]
    assert [d["id"] for d in rows] == registry.enabled_ids()
    assert len(rows) > 4
    assert all(set(d) == {"id", "name", "country", "class", "sides"} for d in rows)


def test_team_access_matrix():
    """Every /d/team endpoint is admin-only (G10.5) — assert the full
    admin/reviewer/viewer x {list, invite, set-role, remove} 200/403 grid, not
    just the happy path."""
    store().put("customers", "cus_team_matrix", {"name": "Matrix Co"})
    h = {"X-Dev-Customer": "cus_team_matrix"}

    for role in ("reviewer", "viewer"):
        rh = {**h, "X-Dev-Role": role}
        assert client.get("/d/team", headers=rh).status_code == 403
        assert client.post("/d/team/invite", json={"email": "x@example.com", "role": "viewer"}, headers=rh).status_code == 403
        assert client.post("/d/team/some-uid/role", json={"role": "viewer"}, headers=rh).status_code == 403
        assert client.post("/d/team/some-uid/remove", headers=rh).status_code == 403

    ah = {**h, "X-Dev-Role": "admin"}
    assert client.get("/d/team", headers=ah).status_code == 200
    r = client.post("/d/team/invite", json={"email": "grid@example.com", "role": "viewer"}, headers=ah)
    assert r.status_code == 201
    uid = r.json()["uid"]
    assert client.post(f"/d/team/{uid}/role", json={"role": "reviewer"}, headers=ah).status_code == 200
    assert client.post(f"/d/team/{uid}/remove", headers=ah).status_code == 200


def test_revoked_id_tokens_are_refused(monkeypatch):
    """S-3 (#275): a verified token minted before the account's validSince is
    a 401; one minted after passes; the lookup is cached per uid; revoking
    claims on removal also revokes refresh tokens and drops the cache entry.
    Only the network is faked — the Identity Toolkit calls and their answers."""
    import httpx
    from fastapi import HTTPException

    from app.routers import dashboard

    calls: list[dict] = []
    since = {"u1": "1000"}

    class _Resp:
        def __init__(self, body): self.body = body
        def raise_for_status(self): pass
        def json(self): return self.body

    def fake_post(url, headers=None, json=None):
        calls.append({"url": url.rsplit(":", 1)[1], **json})
        if url.endswith("accounts:lookup"):
            return _Resp({"users": [{"localId": json["localId"][0], "validSince": since[json["localId"][0]]}]})
        return _Resp({})

    monkeypatch.setattr(dashboard, "_ip_headers", lambda: ({}, "proj"))
    monkeypatch.setattr(httpx, "post", fake_post)
    dashboard._valid_since_cache.clear()

    with pytest.raises(HTTPException) as e:
        dashboard._reject_revoked({"sub": "u1", "auth_time": 999})
    assert e.value.status_code == 401
    dashboard._reject_revoked({"sub": "u1", "auth_time": 1000})  # minted at the boundary: fine
    assert len(calls) == 1  # second check answered from the cache

    dashboard._ip_revoke_claims("u1")
    assert calls[-1]["url"] == "update" and calls[-1]["customAttributes"] == "{}"
    assert int(calls[-1]["validSince"]) >= int(time.time()) - 5  # refresh tokens die too
    since["u1"] = calls[-1]["validSince"]
    with pytest.raises(HTTPException):
        dashboard._reject_revoked({"sub": "u1", "auth_time": 1000})  # cache dropped, re-looked-up, refused

    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down")))
    dashboard._valid_since_cache.clear()
    with pytest.raises(HTTPException) as e:
        dashboard._reject_revoked({"sub": "u2", "auth_time": 5})  # lookup down: fail closed
    assert e.value.status_code == 401


def test_team_invite_sets_claims_role_change_and_audit():
    """Invite writes {email, role, status} into the local/mocked team store
    (the shape _dashboard_auth's cloud path reads back as claims), set-role and
    remove update/clear it, and every change writes an audit event (G10.5)."""
    store().put("customers", "cus_team_flow", {"name": "Flow Co"})
    h = {"X-Dev-Customer": "cus_team_flow"}

    r = client.post("/d/team/invite", json={"email": "New.Hire@Example.com", "role": "reviewer"}, headers=h)
    assert r.status_code == 201
    body = r.json()
    uid = body["uid"]
    assert body["email"] == "new.hire@example.com"
    assert body["role"] == "reviewer"
    assert body["status"] == "active"  # local mode: no real Identity Platform round trip

    stored = store().get("customers", "cus_team_flow")["metadata"]["team"][uid]
    assert stored == {"email": "new.hire@example.com", "role": "reviewer", "status": "active"}

    assert client.post("/d/team/invite", json={"email": "new.hire@example.com", "role": "admin"}, headers=h).status_code == 409
    assert client.post("/d/team/invite", json={"email": "not-an-email", "role": "admin"}, headers=h).status_code == 400
    assert client.post("/d/team/invite", json={"email": "z@example.com", "role": "owner"}, headers=h).status_code == 400

    r = client.post(f"/d/team/{uid}/role", json={"role": "admin"}, headers=h)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert store().get("customers", "cus_team_flow")["metadata"]["team"][uid]["role"] == "admin"
    assert client.post(f"/d/team/{uid}/role", json={"role": "owner"}, headers=h).status_code == 400
    assert client.post("/d/team/unknown-uid/role", json={"role": "admin"}, headers=h).status_code == 404

    listed = client.get("/d/team", headers=h).json()["data"]
    assert {"uid": uid, "email": "new.hire@example.com", "role": "admin", "status": "active"} in listed

    assert client.post(f"/d/team/{uid}/remove", headers=h).status_code == 200
    assert uid not in store().get("customers", "cus_team_flow")["metadata"]["team"]
    assert client.post(f"/d/team/{uid}/remove", headers=h).status_code == 404

    audit = store().list_by_customer("audit", "cus_team_flow")
    assert [a["type"] for a in audit] == ["team_invited", "team_role_changed", "team_removed"]
    assert audit[0]["uid"] == uid and audit[0]["email"] == "new.hire@example.com"
    assert audit[1]["uid"] == uid and audit[1]["role"] == "admin"
    assert audit[2]["uid"] == uid


def test_reviewer_reads_the_assignable_roster_and_assigns_from_it():
    """G10.8: a reviewer could assign a case but not see who exists to assign
    it to, because /d/team is admin-only. /d/team/assignable is the narrower
    door: admin or reviewer, uid + email per member and nothing else (no role,
    no invite status) — and the reviewer then assigns end to end through it,
    including clearing with null (never "")."""
    store().put("customers", "cus_roster", {"name": "Roster Co", "metadata": {"team": {
        "u_amara": {"email": "amara@roster.example", "role": "reviewer", "status": "active"},
        "u_ben": {"email": "ben@roster.example", "role": "admin", "status": "invited"},
    }}})
    store().put("sessions", "vs_roster_case", {
        "id": "vs_roster_case", "customer_id": "cus_roster", "level": "lv_p",
        "status": "review", "reference": "roster-fixture", "extraction": {"fields": {}},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    h = {"X-Dev-Customer": "cus_roster"}
    rh = {**h, "X-Dev-Role": "reviewer"}

    assert client.get("/d/team/assignable", headers={**h, "X-Dev-Role": "viewer"}).status_code == 403
    assert client.get("/d/team", headers=rh).status_code == 403  # still admin-only

    r = client.get("/d/team/assignable", headers=rh)
    assert r.status_code == 200
    assert r.json()["data"] == [
        {"uid": "u_amara", "email": "amara@roster.example"},
        {"uid": "u_ben", "email": "ben@roster.example"},
    ]  # sorted by email, and only these two keys — no role, no status

    uid = r.json()["data"][0]["uid"]
    assert client.post("/d/sessions/vs_roster_case/assign", json={"uid": uid}, headers=rh).json()["assigned_to"] == uid
    assert client.get("/d/sessions/vs_roster_case", headers=rh).json()["assigned_to"] == uid

    # Clearing: null, not "" — an empty string would render as a blank assignee.
    assert client.post("/d/sessions/vs_roster_case/assign", json={"uid": None}, headers=rh).json()["assigned_to"] is None
    assert store().get("sessions", "vs_roster_case")["assigned_to"] is None

    # A uid no longer on the roster still assigns: decorative metadata, not authz.
    assert client.post("/d/sessions/vs_roster_case/assign", json={"uid": "u_gone"}, headers=rh).status_code == 200


def test_session_assign_and_notes_persist():
    """Assignment and a note thread (G10.7): both persist on the session doc /
    event stream and are readable again on a fresh GET — i.e. survive a reload
    — without ever touching status (golden rule: only state.transition does that)."""
    store().put("sessions", "vs_case_mgmt", {
        "id": "vs_case_mgmt", "customer_id": "cus_p", "level": "lv_p",
        "status": "review", "reference": "case-mgmt-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    h = {"X-Dev-Customer": "cus_p"}

    r = client.post("/d/sessions/vs_case_mgmt/assign", json={"uid": "rev_amara"}, headers=h)
    assert r.status_code == 200 and r.json()["assigned_to"] == "rev_amara"

    r1 = client.post("/d/sessions/vs_case_mgmt/notes", json={"text": "Doc looks fine, waiting on liveness re-check."}, headers=h)
    assert r1.status_code == 200 and r1.json()["by"] == "admin"
    r2 = client.post("/d/sessions/vs_case_mgmt/notes", json={"text": "Approved after manual liveness check."}, headers=h)
    assert r2.status_code == 200

    assert store().get("sessions", "vs_case_mgmt")["assigned_to"] == "rev_amara"

    # A fresh GET (a reload) sees the same assignment and both notes in order.
    detail = client.get("/d/sessions/vs_case_mgmt", headers=h).json()
    assert detail["assigned_to"] == "rev_amara"
    assert detail["status"] == "review"  # unaffected by either write
    notes = [e for e in detail["events"] if e["type"] == "note"]
    assert [n["text"] for n in notes] == [
        "Doc looks fine, waiting on liveness re-check.",
        "Approved after manual liveness check.",
    ]
    assert all(n["by"] == "admin" for n in notes)

    row = next(s for s in client.get("/d/sessions?status=review", headers=h).json()["data"] if s["id"] == "vs_case_mgmt")
    assert row["assigned_to"] == "rev_amara"

    assert client.post("/d/sessions/vs_case_mgmt/assign", json={"uid": None}, headers=h).json()["assigned_to"] is None
    assert store().get("sessions", "vs_case_mgmt")["assigned_to"] is None

    assert client.post("/d/sessions/vs_case_mgmt/notes", json={"text": ""}, headers=h).status_code == 400
    assert client.post("/d/sessions/vs_case_mgmt/assign", json={"uid": "  "}, headers=h).status_code == 400
    assert client.post("/d/sessions/does-not-exist/assign", json={"uid": "x"}, headers=h).status_code == 404
    assert client.post("/d/sessions/does-not-exist/notes", json={"text": "x"}, headers=h).status_code == 404

    vh = {**h, "X-Dev-Role": "viewer"}
    assert client.post("/d/sessions/vs_case_mgmt/assign", json={"uid": "x"}, headers=vh).status_code == 403
    assert client.post("/d/sessions/vs_case_mgmt/notes", json={"text": "x"}, headers=vh).status_code == 403


def test_review_sla_breach_highlight():
    """A review open for 3 days breaches the (fixed, 24h) SLA; a just-opened
    one doesn't — both the session-detail and the review-queue list carry it
    (G10.7)."""
    three_days_ago = time.time() - 3 * 86400
    store().put("sessions", "vs_sla_breach", {
        "id": "vs_sla_breach", "customer_id": "cus_p", "level": "lv_p",
        "status": "review", "reference": "sla-breach-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    store().append_event("vs_sla_breach", {"type": "status", "to": "review", "at": three_days_ago})

    store().put("sessions", "vs_sla_fresh", {
        "id": "vs_sla_fresh", "customer_id": "cus_p", "level": "lv_p",
        "status": "review", "reference": "sla-fresh-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    store().append_event("vs_sla_fresh", {"type": "status", "to": "review"})

    h = {"X-Dev-Customer": "cus_p"}
    breached = client.get("/d/sessions/vs_sla_breach", headers=h).json()
    assert breached["review"]["breach"] is True
    assert breached["review"]["age_hours"] >= 24

    fresh = client.get("/d/sessions/vs_sla_fresh", headers=h).json()
    assert fresh["review"]["breach"] is False

    rows = {s["id"]: s for s in client.get("/d/sessions?status=review", headers=h).json()["data"]}
    assert rows["vs_sla_breach"]["review"]["breach"] is True
    assert rows["vs_sla_fresh"]["review"]["breach"] is False

    # Outside review, the SLA clock isn't running.
    store().put("sessions", "vs_sla_na", {
        "id": "vs_sla_na", "customer_id": "cus_p", "level": "lv_p",
        "status": "approved", "reference": "sla-na-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    assert client.get("/d/sessions/vs_sla_na", headers=h).json()["review"] is None


def test_review_sla_configured_window():
    """G10.9: a per-customer review_sla_hours overrides the 24h default — a
    5h-old review breaches a 4h window, a 3h-old one doesn't."""
    h = {"X-Dev-Customer": "cus_p"}
    doc = store().get("customers", "cus_p") or {}
    store().put("customers", "cus_p", {**doc, "review_sla_hours": 4})
    try:
        store().put("sessions", "vs_sla_cfg_breach", {
            "id": "vs_sla_cfg_breach", "customer_id": "cus_p", "level": "lv_p",
            "status": "review", "reference": "sla-cfg-breach-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        store().append_event("vs_sla_cfg_breach", {"type": "status", "to": "review", "at": time.time() - 5 * 3600})

        store().put("sessions", "vs_sla_cfg_ok", {
            "id": "vs_sla_cfg_ok", "customer_id": "cus_p", "level": "lv_p",
            "status": "review", "reference": "sla-cfg-ok-fixture", "extraction": {"fields": {}}, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        store().append_event("vs_sla_cfg_ok", {"type": "status", "to": "review", "at": time.time() - 3 * 3600})

        assert client.get("/d/sessions/vs_sla_cfg_breach", headers=h).json()["review"]["breach"] is True
        assert client.get("/d/sessions/vs_sla_cfg_ok", headers=h).json()["review"]["breach"] is False

        rows = {s["id"]: s for s in client.get("/d/sessions?status=review", headers=h).json()["data"]}
        assert rows["vs_sla_cfg_breach"]["review"]["breach"] is True
        assert rows["vs_sla_cfg_ok"]["review"]["breach"] is False
    finally:
        doc = store().get("customers", "cus_p") or {}
        doc.pop("review_sla_hours", None)
        store().put("customers", "cus_p", doc)


def test_cloud_dashboard_door_fails_closed(monkeypatch):
    """The /d door with local mode off — the half of _dashboard_auth that runs
    in production and that no other test in this suite reaches, because every
    module here forces VERITAS_LOCAL=1.

    No token, a garbage token and the local dev header must all 401. The third
    is the one worth pinning: X-Dev-Customer is unauthenticated identity, and it
    must not be a way past the cloud door. Hermetic — a garbage JWT fails header
    decode before any certificate fetch.
    """
    from app.config import settings

    monkeypatch.setattr(settings(), "local", False)
    assert client.get("/d/sessions").status_code == 401
    assert client.get("/d/sessions", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/d/sessions", headers={"X-Dev-Customer": "cus_p"}).status_code == 401


def test_offboard_is_admin_only_and_erases_the_whole_tenant():
    """Bulk, irreversible erasure of every session a tenant has. It had no test
    at all: the admin check could be deleted and the suite stayed green, and the
    endpoint did not even read X-Dev-Role, so a reviewer was indistinguishable
    from an admin locally."""
    store().put("customers", "cus_offb", {"name": "Offboard Co"})
    store().put("levels", "lv_offb", {
        "id": "lv_offb", "customer_id": "cus_offb", "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })
    offb_key = mint_key("cus_offb", live=False)
    sids = [
        client.post("/v1/sessions", json={"level": "lv_offb", "reference": f"offb-{i}"},
                    headers=auth(offb_key)).json()["id"]
        for i in range(3)
    ]
    h = {"X-Dev-Customer": "cus_offb"}

    assert client.post("/d/offboard", headers={**h, "X-Dev-Role": "reviewer"}).status_code == 403
    assert all(store().get("sessions", sid).get("erased") is not True for sid in sids)

    r = client.post("/d/offboard", headers={**h, "X-Dev-Role": "admin"})
    assert r.status_code == 200
    assert r.json()["erased_sessions"] == len(sids)
    assert all(store().get("sessions", sid)["erased"] is True for sid in sids)
    # Idempotent: already-erased sessions are not re-erased, so a second click
    # does not report a second tenant's worth of work.
    assert client.post("/d/offboard", headers={**h, "X-Dev-Role": "admin"}).json()["erased_sessions"] == 0


def test_cancel_and_cancel_existing(key):
    """POST /v1/sessions/{id}/cancel is a published operation with a 409 branch
    and had no test; nor did the cancel_existing flag that reaches the same
    transition. api-contract.sh cannot cover either — it is GET-only."""
    sid = client.post("/v1/sessions", json={"level": "lv_p", "reference": "cancel-me"},
                      headers=auth(key)).json()["id"]

    r = client.post(f"/v1/sessions/{sid}/cancel", headers=auth(key))
    assert r.status_code == 200 and r.json()["status"] == "canceled"
    assert store().get("sessions", sid)["status"] == "canceled"

    again = client.post(f"/v1/sessions/{sid}/cancel", headers=auth(key))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "session_terminal"

    # cancel_existing: the previous open session on the same reference goes
    # first, so a tenant retrying a link does not leave two live journeys.
    first = client.post("/v1/sessions", json={"level": "lv_p", "reference": "cancel-existing"},
                        headers=auth(key)).json()["id"]
    second = client.post("/v1/sessions", json={"level": "lv_p", "reference": "cancel-existing", "cancel_existing": True},
                         headers=auth(key))
    assert second.status_code == 201
    assert store().get("sessions", first)["status"] == "canceled"
    assert store().get("sessions", second.json()["id"])["status"] == "created"


def test_list_endpoints_never_500_on_a_degenerate_limit(key):
    """schemathesis (e2e/api-contract.sh) found GET /v1/sessions answering 500:
    limit=0 makes an empty page whose length equals the limit, and the
    next-cursor line indexed rows[-1]. Same shape on /v1/events."""
    for q in ("limit=0", "limit=-5", "status=null&limit=0"):
        r = client.get(f"/v1/sessions?{q}", headers=auth(key))
        assert r.status_code == 200, (q, r.text)
        assert isinstance(r.json()["data"], list)  # clamped to one row, not a stack trace
        r = client.get(f"/v1/events?{q}", headers=auth(key))
        assert r.status_code == 200, (q, r.text)


def test_cancel_existing_never_crosses_the_sandbox_live_line(key):
    """A test key retrying a reference used to cancel the customer's LIVE
    session with the same reference (list_sessions(..., live=None))."""
    store().put("sessions", "vs_live_same_ref", {
        "id": "vs_live_same_ref", "customer_id": "cus_p", "live": True, "level": "lv_p",
        "status": "doc_captured", "reference": "shared-ref", "extraction": {"fields": {}},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    r = client.post("/v1/sessions", json={"level": "lv_p", "reference": "shared-ref", "cancel_existing": True},
                    headers=auth(key))
    assert r.status_code == 201
    assert store().get("sessions", "vs_live_same_ref")["status"] == "doc_captured"


def test_cancel_from_review_and_deciding_never_500(key):
    """POST /cancel raised an unhandled 500 for review and deciding (no edge in
    state.ALLOWED). Review is now cancelable — a tenant withdrawing a case —
    and deciding answers 409 bad_state, the one instant a verdict is landing."""
    sid = client.post("/v1/sessions", json={"level": "lv_p", "reference": "review-cancel"},
                      headers=auth(key)).json()["id"]
    store().update_session(sid, lambda d: {**d, "status": "review"})
    r = client.post(f"/v1/sessions/{sid}/cancel", headers=auth(key))
    assert r.status_code == 200 and store().get("sessions", sid)["status"] == "canceled"

    sid2 = client.post("/v1/sessions", json={"level": "lv_p", "reference": "deciding-cancel"},
                       headers=auth(key)).json()["id"]
    store().update_session(sid2, lambda d: {**d, "status": "deciding"})
    r = client.post(f"/v1/sessions/{sid2}/cancel", headers=auth(key))
    assert r.status_code == 409 and r.json()["error"]["code"] == "bad_state"
    assert store().get("sessions", sid2)["status"] == "deciding"
