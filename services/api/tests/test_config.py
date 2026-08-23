"""The bootstrap writes a newline into every secret an environment has not
configured, because Secret Manager refuses a genuinely empty payload. That is
only "switched off" if the whitespace never reaches the code reading it."""

import app.config as config


def test_a_whitespace_only_secret_reads_as_unset(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", "\n")
    assert config._secret("STRIPE_API_KEY") == ""


def test_a_trailing_newline_never_reaches_a_signing_seed(monkeypatch):
    monkeypatch.setenv("REPORT_SIGNING_KEY", "c2VlZA\n")
    assert config._secret("REPORT_SIGNING_KEY") == "c2VlZA"


def test_an_unset_secret_keeps_its_default(monkeypatch):
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    assert config._secret("API_KEY_PEPPER", "dev-pepper") == "dev-pepper"
