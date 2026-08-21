"""G6.2 — the issuer identity: the did:web document, the key behind it, and
the sign->verify roundtrip every later part of the layer stands on."""

import base64

import jwt
import pytest
from fastapi.testclient import TestClient

from app import report
from app.config import settings
from app.main import app
from app.vc import keys

client = TestClient(app)


@pytest.fixture()
def rotating(monkeypatch):
    """A second published key, as a rotation would leave behind: published in
    did.json, not the one we sign with."""
    other = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    monkeypatch.setattr(settings(), "vc_published_keys", other)
    return other


def test_did_is_the_origin_that_publishes_the_document(monkeypatch):
    monkeypatch.setattr(settings(), "verify_base_url", "https://verify.example.com")
    assert keys.issuer_did() == "did:web:verify.example.com"
    # A development origin carries a port, which did:web percent-encodes.
    monkeypatch.setattr(settings(), "verify_base_url", "http://localhost:8088")
    assert keys.issuer_did() == "did:web:localhost%3A8088"


def test_the_credential_signer_is_not_the_report_signer():
    """T-KC-1. One compromise must not take both surfaces at once: reports are
    archived documents checked against the key that signed them, credentials
    are live and have to stop working immediately, and one key cannot be
    recovered both ways."""
    assert keys.public_key_b64() != report.public_key_b64()
    assert keys.active_key_id() != report.key_id()
    # Same formula over different keys, on purpose: `vk1_` means "a Veritas
    # signing key" on both surfaces, and which one signed a token is answered
    # by the id rather than by its shape.
    assert keys.active_key_id().startswith("vk1_") and report.key_id().startswith("vk1_")


def test_did_json_publishes_the_credential_key_and_not_the_report_key():
    """The report key has its own publication channel (/v1/report-key) and no
    business in an assertionMethod: it never asserts anything about a person."""
    published = [m["publicKeyJwk"]["x"] for m in client.get("/.well-known/did.json").json()["verificationMethod"]]
    assert report.public_key_b64() not in published


def test_the_cloud_refuses_to_sign_a_credential_with_the_development_key(monkeypatch):
    """A credential signed by a seed that is in the source tree is worse than
    no credential — it is a forgeable statement about a person."""
    monkeypatch.setattr(settings(), "credential_signing_key", "")
    monkeypatch.setattr(settings(), "local", False)
    monkeypatch.setattr(keys, "emulated", lambda: False)
    with pytest.raises(RuntimeError, match="CREDENTIAL_SIGNING_KEY"):
        keys.signing_key()


def test_did_document_publishes_the_active_key():
    doc = client.get("/.well-known/did.json")
    assert doc.status_code == 200
    body = doc.json()
    assert body["id"] == keys.issuer_did()
    method = body["verificationMethod"][0]
    assert method["id"] == f"{keys.issuer_did()}#{keys.active_key_id()}"
    assert method["publicKeyJwk"] == {"kty": "OKP", "crv": "Ed25519", "x": keys.public_key_b64()}
    assert body["assertionMethod"] == [method["id"]]


def test_did_document_is_publicly_fetchable():
    """A verifier who has never met us resolves this, from a browser wallet
    included. No auth, and an open CORS header on this one document."""
    doc = client.get("/.well-known/did.json")
    assert doc.headers["access-control-allow-origin"] == "*"
    assert "max-age" in doc.headers["cache-control"]
    assert doc.headers["content-type"].startswith("application/did+json")


def test_rotation_publishes_both_keys_active_first(rotating):
    body = client.get("/.well-known/did.json").json()
    published = [m["publicKeyJwk"]["x"] for m in body["verificationMethod"]]
    assert published == [keys.public_key_b64(), rotating]
    assert len(body["assertionMethod"]) == 2


def test_sign_verify_roundtrip():
    token = keys.sign({"hello": "world"}, typ="test+jwt")
    assert keys.verify(token, typ="test+jwt") == {"hello": "world"}
    assert jwt.get_unverified_header(token)["kid"] == f"{keys.issuer_did()}#{keys.active_key_id()}"


def test_a_tampered_payload_does_not_verify():
    header, payload, signature = keys.sign({"sub": "sub_1"}, typ="test+jwt").split(".")
    forged = base64.urlsafe_b64encode(b'{"sub":"sub_2"}').decode().rstrip("=")
    with pytest.raises(jwt.InvalidSignatureError):
        keys.verify(f"{header}.{forged}.{signature}", typ="test+jwt")


def test_a_key_we_do_not_publish_does_not_verify():
    """The `kid` names the key; our published list decides whether it counts.
    This is what retiring a key out of did.json actually does."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    stranger = Ed25519PrivateKey.generate()
    token = jwt.encode({"sub": "x"}, stranger, algorithm="EdDSA",
                       headers={"typ": "test+jwt", "kid": f"{keys.issuer_did()}#vk1_0000000000000000"})
    with pytest.raises(jwt.InvalidTokenError, match="does not publish"):
        keys.verify(token, typ="test+jwt")


def test_a_retired_key_still_verifies_while_it_is_published(rotating):
    """The whole point of leaving the outgoing key in did.json: credentials it
    already signed keep verifying until they expire."""
    assert keys.public_key_for(f"{keys.issuer_did()}#{keys.key_id(rotating)}") is not None


def test_publishing_the_report_key_is_how_the_split_is_cut_over(monkeypatch):
    """Credentials already in circulation were signed by the report key. The
    transition is the ordinary rotation, run once: publish that key's public
    half until the last credential it signed expires, then drop it. Without
    this step every live credential stops resolving on the day of the split."""
    monkeypatch.setattr(settings(), "vc_published_keys", report.public_key_b64())
    old = jwt.encode({"sub": "x"}, report.signing_key(), algorithm="EdDSA",
                     headers={"typ": "vc+jwt", "kid": f"{keys.issuer_did()}#{report.key_id()}"})
    assert keys.verify(old, typ="vc+jwt") == {"sub": "x"}

    monkeypatch.setattr(settings(), "vc_published_keys", "")
    with pytest.raises(jwt.InvalidTokenError, match="does not publish"):
        keys.verify(old, typ="vc+jwt")


def test_the_algorithm_is_pinned_not_read_from_the_token():
    """alg=none and the HMAC confusion trick, both refused before the key is
    even looked at."""
    unsigned = jwt.encode({"sub": "x"}, None, algorithm="none",
                          headers={"typ": "test+jwt", "kid": keys.active_key_id()})
    with pytest.raises(jwt.InvalidTokenError):
        keys.verify(unsigned, typ="test+jwt")


def test_typ_mismatch_is_refused():
    token = keys.sign({"sub": "x"}, typ="vc+jwt")
    with pytest.raises(jwt.InvalidTokenError, match="expected typ"):
        keys.verify(token, typ="statuslist+jwt")
