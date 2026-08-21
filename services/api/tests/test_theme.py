"""G10.3 — white-label theming: tenant logo/colors on /d/settings, plan-gated
by the G7.3 white_label feature, applied to the GET /j/session bootstrap."""

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.db import store
from app.main import app
from app.theme import PNG_MAGIC

client = TestClient(app)

SAFE_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
SCRIPT_SVG = b"<svg xmlns=\"http://www.w3.org/2000/svg\"><script>alert(1)</script></svg>"
HANDLER_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><rect onload="alert(1)" width="1" height="1"/></svg>'
FAKE_PNG = PNG_MAGIC + b"\x00" * 32


@pytest.fixture()
def tenant():
    def make(cid: str, **doc) -> None:
        store().put("customers", cid, {"name": "Themed", **doc})

    return make


def _headers(cid: str, role: str = "admin") -> dict[str, str]:
    return {"X-Dev-Customer": cid, "X-Dev-Role": role}


def _upload(cid: str, data: bytes, filename: str, content_type: str, role: str = "admin"):
    return client.post(
        "/d/settings/logo",
        files={"file": (filename, data, content_type)},
        headers=_headers(cid, role),
    )


# ---------- plan gate ----------

def test_starter_tenant_cannot_set_colors(tenant):
    tenant("cus_theme_starter")
    r = client.patch("/d/settings", json={"primary_color": "#112233"}, headers=_headers("cus_theme_starter"))
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "plan_upgrade_required"
    assert store().get("customers", "cus_theme_starter").get("theme") is None


def test_starter_tenant_logo_upload_is_plan_gated(tenant):
    tenant("cus_theme_starter_logo")
    r = _upload("cus_theme_starter_logo", FAKE_PNG, "logo.png", "image/png")
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "plan_upgrade_required"


def test_an_unrelated_settings_patch_is_not_gated_by_theme(tenant):
    """PATCHing a field that has nothing to do with theming must not trip the
    white_label check on a starter tenant — only writing a color does."""
    tenant("cus_theme_unrelated")
    r = client.patch("/d/settings", json={"retention_days": 120}, headers=_headers("cus_theme_unrelated"))
    assert r.status_code == 200


# ---------- colors ----------

def test_growth_tenant_can_set_and_read_back_colors(tenant):
    tenant("cus_theme_growth", plan="growth")
    r = client.patch(
        "/d/settings",
        json={"primary_color": "#112233", "accent_color": "#445566"},
        headers=_headers("cus_theme_growth"),
    )
    assert r.status_code == 200, r.text
    assert r.json()["primary_color"] == "#112233"
    assert r.json()["accent_color"] == "#445566"

    got = client.get("/d/settings", headers=_headers("cus_theme_growth")).json()
    assert got["primary_color"] == "#112233" and got["accent_color"] == "#445566"


def test_invalid_hex_color_is_rejected(tenant):
    tenant("cus_theme_badhex", plan="growth")
    r = client.patch("/d/settings", json={"primary_color": "red"}, headers=_headers("cus_theme_badhex"))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"


def test_null_clears_a_previously_set_color(tenant):
    tenant("cus_theme_clear", plan="enterprise")
    client.patch("/d/settings", json={"primary_color": "#112233"}, headers=_headers("cus_theme_clear"))
    r = client.patch("/d/settings", json={"primary_color": None}, headers=_headers("cus_theme_clear"))
    assert r.status_code == 200
    assert r.json()["primary_color"] is None


# ---------- logo upload: PNG accepted, dangerous SVG rejected ----------

def test_png_logo_is_accepted(tenant):
    tenant("cus_theme_png", plan="growth")
    r = _upload("cus_theme_png", FAKE_PNG, "logo.png", "image/png")
    assert r.status_code == 201, r.text
    assert r.json()["logo_url"]
    assert client.get("/d/settings", headers=_headers("cus_theme_png")).json()["logo_url"]


def test_safe_svg_logo_is_accepted(tenant):
    tenant("cus_theme_svg", plan="growth")
    r = _upload("cus_theme_svg", SAFE_SVG, "logo.svg", "image/svg+xml")
    assert r.status_code == 201, r.text
    assert r.json()["logo_url"]


@pytest.mark.parametrize("payload", [SCRIPT_SVG, HANDLER_SVG])
def test_svg_with_a_script_or_event_handler_is_rejected(tenant, payload):
    tenant("cus_theme_svg_bad", plan="growth")
    r = _upload("cus_theme_svg_bad", payload, "logo.svg", "image/svg+xml")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"
    # Nothing partial got written — a rejected upload leaves no logo behind.
    assert client.get("/d/settings", headers=_headers("cus_theme_svg_bad")).json()["logo_url"] is None


def test_non_image_upload_is_rejected(tenant):
    tenant("cus_theme_bad_upload", plan="growth")
    r = _upload("cus_theme_bad_upload", b"not an image", "logo.txt", "text/plain")
    assert r.status_code == 400


def test_logo_upload_requires_admin_role(tenant):
    tenant("cus_theme_viewer", plan="growth")
    r = _upload("cus_theme_viewer", FAKE_PNG, "logo.png", "image/png", role="viewer")
    assert r.status_code == 403


# ---------- journey bootstrap ----------

def _level(lid: str, cid: str) -> None:
    store().put("levels", lid, {
        "id": lid, "customer_id": cid, "documents": ["bd_nid_smart"],
        "steps": ["document", "face"], "thresholds": {}, "auto_approve": True,
    })


def _bootstrap_for(cid: str, lid: str) -> dict:
    key = mint_key(cid, live=False)
    r = client.post("/v1/sessions", json={"level": lid}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201, r.text
    token = r.json()["url"].rsplit("/s/", 1)[1]
    return client.get(f"/j/session?token={token}").json()


def test_journey_bootstrap_carries_the_theme_and_flags_white_label(tenant):
    tenant("cus_theme_journey", plan="enterprise")
    _level("lv_theme_journey", "cus_theme_journey")
    client.patch("/d/settings", json={"primary_color": "#abcdef"}, headers=_headers("cus_theme_journey"))
    _upload("cus_theme_journey", FAKE_PNG, "logo.png", "image/png")

    theme = _bootstrap_for("cus_theme_journey", "lv_theme_journey")["theme"]
    assert theme["white_label"] is True
    assert theme["primary_color"] == "#abcdef"
    assert theme["logo_url"]


def test_journey_bootstrap_withholds_theme_without_the_plan_feature(tenant):
    """Defense in depth: even if a starter tenant's row somehow carries theme
    data (the PATCH/upload gates should have stopped it getting there), an
    applicant's browser never sees it."""
    tenant("cus_theme_journey_starter", theme={"primary_color": "#ff00ff", "logo_ext": "png"})
    _level("lv_theme_journey_starter", "cus_theme_journey_starter")

    theme = _bootstrap_for("cus_theme_journey_starter", "lv_theme_journey_starter")["theme"]
    assert theme == {"logo_url": None, "primary_color": None, "accent_color": None, "white_label": False}


def test_journey_bootstrap_has_no_theme_leakage_for_a_tenant_that_never_set_one(tenant):
    tenant("cus_theme_journey_growth_unset", plan="growth")
    _level("lv_theme_journey_growth_unset", "cus_theme_journey_growth_unset")

    theme = _bootstrap_for("cus_theme_journey_growth_unset", "lv_theme_journey_growth_unset")["theme"]
    assert theme["white_label"] is True
    assert theme["logo_url"] is None and theme["primary_color"] is None
