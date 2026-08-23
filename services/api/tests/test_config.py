"""The bootstrap writes a newline into every secret an environment has not
configured, because Secret Manager refuses a genuinely empty payload. That is
only "switched off" if the whitespace never reaches the code reading it — and
only safe if it stops short of the one secret that must not be normalised.

Settings' field defaults bind when the class body runs, so each case executes a
throwaway copy of the module under its own name. Reloading app.config itself
would swap the settings() cache out from under every module that imported it.
"""

import importlib.util

import app.config as config


def fresh(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("config_probe", config.__file__)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.Settings()


def test_a_whitespace_only_secret_reads_as_unset(monkeypatch):
    assert fresh(monkeypatch, STRIPE_API_KEY="\n").stripe_api_key == ""


def test_a_trailing_newline_never_reaches_a_signing_seed(monkeypatch):
    assert fresh(monkeypatch, REPORT_SIGNING_KEY="c2VlZA\n").report_signing_key == "c2VlZA"


def test_the_pepper_keeps_whatever_whitespace_it_was_created_with(monkeypatch):
    """Three one-way digests are salted with it — API key lookup, IP pseudonyms,
    wallet tokens — so normalising the pepper invalidates every hash already
    stored, which surfaces as every live API key being rejected at once."""
    assert fresh(monkeypatch, API_KEY_PEPPER="abc=\n").api_key_pepper == "abc=\n"
