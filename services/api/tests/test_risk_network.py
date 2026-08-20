"""G3.2: IP -> {country, asn, is_datacenter, is_vpn}, and the refresh cron that
feeds it. Hermetic — the table is built from a few fixture rows, nothing
reaches the network."""

import json
import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.auth import mint_key
from app.config import settings
from app.db import store
from app.main import app
from app.risk import network
from app.storage import objects

client = TestClient(app)

# start, end, asn, country. 14061 is DigitalOcean (hosting), 136787 is NordVPN,
# 24432 is a residential Bangladeshi ISP. 203.0.113.0/24 is left unrouted on
# purpose so a lookup inside it is a miss, not a wrong answer.
ROWS = [
    ("1.1.1.0", "1.1.1.255", 13335, "US"),
    ("103.108.140.0", "103.108.140.255", 24432, "BD"),
    ("134.209.0.0", "134.209.255.255", 14061, "NL"),
    ("185.65.134.0", "185.65.134.255", 136787, "SE"),
    ("2400:cb00::", "2400:cb00:ffff:ffff:ffff:ffff:ffff:ffff", 13335, "US"),
]

IP2ASN_TSV = "\n".join(f"{a}\t{b}\t{n}\t{cc}\tSOME NETWORK" for a, b, n, cc in ROWS).encode()
BAD_ASN_CSV = b'ASN,Entity\n14061,"DigitalOcean"\n136787,"TEFINCOM"\nnot-a-number,junk\n'


@pytest.fixture()
def table():
    """Publish the fixture table into the (in-memory) assets bucket and clear
    the per-instance cache, the way a cron run would."""
    objects().write(settings().assets_bucket, network.TABLE_PATH, network.pack_table(ROWS))
    network.reset_cache()
    yield
    network.reset_cache()


def test_lookup_resolves_v4_v6_and_misses_honestly(table):
    facts = network.network_facts("103.108.140.7")
    assert {k: v for k, v in facts.items() if k != "ip_hash"} == {
        "country": "BD", "asn": 24432, "is_datacenter": False, "is_vpn": False,
    }
    assert network.network_facts("2400:cb00::1")["asn"] == 13335
    # Boundaries are inclusive on both ends.
    assert network.network_facts("134.209.0.0")["asn"] == 14061
    assert network.network_facts("134.209.255.255")["asn"] == 14061
    # A gap between ranges yields no ASN — never the neighbouring range's
    # answer — but still an ip_hash, which is all velocity counting needs.
    gap = network.network_facts("203.0.113.9")
    assert set(gap) == {"ip_hash"}
    # Anything that isn't an address gets nothing, not a hash of the garbage.
    assert network.network_facts("not-an-ip") is None
    assert network.network_facts("") is None


def test_ip_hash_is_stable_peppered_and_namespaced(table):
    a = network.network_facts("103.108.140.7")["ip_hash"]
    assert a == network.network_facts("103.108.140.7")["ip_hash"]
    assert a != network.network_facts("103.108.140.8")["ip_hash"]
    # Namespacing keeps the same input from colliding across features.
    assert network.pseudonym("ip", "x") != network.pseudonym("device", "x")


def test_hosting_and_vpn_asns_are_flagged(table):
    assert network.network_facts("134.209.1.1")["is_datacenter"] is True
    assert network.network_facts("134.209.1.1")["is_vpn"] is False
    vpn = network.network_facts("185.65.134.4")
    # A VPN operator's own AS is a datacenter too — the exit sits in one.
    assert (vpn["is_vpn"], vpn["is_datacenter"]) == (True, True)


def test_disabled_without_a_table():
    """No cron run yet is the normal state on a fresh project: no geo, no
    error, no effect on the journey — and velocity counting still works,
    because ip_hash needs no table."""
    network.reset_cache()
    objects().objects.pop(f"{settings().assets_bucket}/{network.TABLE_PATH}", None)
    assert set(network.network_facts("134.209.1.1")) == {"ip_hash"}
    network.reset_cache()


def test_client_ip_prefers_the_forwarded_hop():
    class Req:
        def __init__(self, headers, peer):
            self.headers, self.client = headers, peer

    class Peer:
        host = "169.254.1.1"  # what Cloud Run sees behind Hosting

        def __init__(self, host="169.254.1.1"):
            self.host = host

    assert network.client_ip(Req({"x-forwarded-for": "203.0.113.7, 35.191.0.1"}, Peer())) == "203.0.113.7"
    assert network.client_ip(Req({"x-forwarded-for": " 203.0.113.7 "}, Peer())) == "203.0.113.7"
    assert network.client_ip(Req({}, Peer("198.51.100.4"))) == "198.51.100.4"
    assert network.client_ip(Req({}, None)) == ""


def test_refresh_cron_publishes_a_readable_table(monkeypatch):
    from app.routers import internal

    monkeypatch.setattr(internal, "_fetch", lambda url: IP2ASN_TSV if "iptoasn" in url else BAD_ASN_CSV)
    network.reset_cache()
    r = client.post("/internal/cron/geoip-refresh")
    assert r.status_code == 200, r.text
    assert r.json()["ranges"] == len(ROWS)

    sets = json.loads(objects().read(settings().assets_bucket, network.ASN_SETS_PATH))
    assert 14061 in sets["datacenter"] and 136787 in sets["vpn"]
    # The published table is what the lookup then serves — no restart needed.
    assert network.network_facts("1.1.1.1")["country"] == "US"
    network.reset_cache()


@pytest.fixture(scope="module")
def key() -> str:
    store().put("customers", "cus_net", {"name": "Net"})
    store().put("levels", "lv_net", {
        "id": "lv_net", "customer_id": "cus_net",
        "documents": ["bd_nid_smart"], "steps": ["document", "face"],
        "thresholds": {}, "auto_approve": True,
    })
    return mint_key("cus_net", live=False)


def test_journey_records_network_at_consent_and_at_face(key, table):
    """The lookup runs where the applicant actually is: consent, then again at
    the face submit that decides. /v1/sessions is deliberately not a call site —
    it is a server-to-server request and would geolocate the customer."""
    r = client.post("/v1/sessions", json={"level": "lv_net", "reference": "net-1"}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]

    client.post("/j/consent", json={"token": token}, headers={"X-Forwarded-For": "103.108.140.7"})
    net = store().get("sessions", sid)["signals"]["network"]
    assert {k: v for k, v in net.items() if k != "ip_hash"} == {
        "country": "BD", "asn": 24432, "is_datacenter": False, "is_vpn": False,
    }

    client.post("/j/upload-url", json={"token": token, "kind": "doc-front", "doc_type": "bd_nid_smart"})
    client.post("/j/extract", json={"token": token})
    client.post("/j/confirm", json={"token": token})
    client.post("/j/face", json={"token": token}, headers={"X-Forwarded-For": "134.209.1.1"})

    signals = store().get("sessions", sid)["signals"]
    assert signals["network"]["asn"] == 24432          # consent record untouched
    assert signals["network_at_face"]["is_datacenter"] is True


def test_device_hints_and_network_coexist(key, table):
    """Two writers, one field: neither may clobber the other."""
    r = client.post("/v1/sessions", json={"level": "lv_net", "reference": "net-2"}, headers={"Authorization": f"Bearer {key}"})
    sid, token = r.json()["id"], r.json()["url"].rsplit("/s/", 1)[1]
    client.post(
        "/j/consent",
        json={"token": token, "signals": {"user_agent": "Chrome/124.0", "webdriver": True}},
        headers={"X-Forwarded-For": "134.209.1.1"},
    )
    signals = store().get("sessions", sid)["signals"]
    assert signals["webdriver"] is True and signals["network"]["asn"] == 14061
