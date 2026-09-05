import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import type { CredentialView } from "../../lib/api";
import { fieldLabel } from "../../lib/format";
import { useT } from "../../lib/i18n";
import { passkeysAvailable, register } from "../../lib/webauthn";
import s from "./KeepCredential.module.css";

type Saved = { how: "passkey" } | { how: "link"; sent: boolean; url: string };

/** "Keep this ID check" (G6.6, direction B): the offer, in full, on a screen of
    its own. The applicant sees the exact fields that would be kept before
    anything is saved, which is the honest version of consent and the thing a
    regulator asks about. */
export function KeepCredential() {
  const navigate = useNavigate();
  const [credential, setCredential] = useState<CredentialView | null>(null);
  const [passkeys, setPasskeys] = useState(false);
  const [busy, setBusy] = useState<"" | "passkey" | "link">("");
  const [saved, setSaved] = useState<Saved | null>(null);
  const [error, setError] = useState("");
  const t = useT();

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.credential(), passkeysAvailable()])
      .then(([view, available]) => {
        if (cancelled) return;
        setCredential(view);
        setPasskeys(available);
        // Already kept — reopening this screen should say so rather than
        // offer it again and then refuse (the server allows one binding, and
        // will not mint a bearer link for a wallet behind a passkey).
        if (view.has_passkey) setSaved({ how: "passkey" });
      })
      // Nothing to keep, or the session moved on. The result screen is still
      // true, so send them back to it rather than to an error.
      .catch(() => !cancelled && navigate("/result?status=approved", { replace: true }));
    return () => {
      cancelled = true;
    };
  }, [navigate]);

  async function savePasskey() {
    setBusy("passkey");
    setError("");
    try {
      const start = await api.keepChallenge();
      const registration = await register({
        challenge: start.challenge,
        rpId: start.rp_id,
        userId: start.vc_id,
        userName: start.user_name,
      });
      if (!registration) {
        // The browser produced no exportable key. Saying so and pointing at
        // the link beats a passkey the server could never check against.
        setError(t("keep.passkeyUnusable"));
        setBusy("");
        return;
      }
      await api.keepPasskey({ ...registration });
      setSaved({ how: "passkey" });
    } catch {
      setError(t("keep.passkeyFail"));
    }
    setBusy("");
  }

  async function saveLink() {
    setBusy("link");
    setError("");
    try {
      const { sent, url } = await api.keepLink();
      setSaved({ how: "link", sent, url });
    } catch {
      setError(t("keep.linkFail"));
    }
    setBusy("");
  }

  if (!credential) {
    return (
      <main className="page page--center">
        <p className="t-body">{t("common.loading")}</p>
      </main>
    );
  }

  if (saved) {
    return (
      <JourneyShell
        footer={
          <Button block variant="secondary" onClick={() => navigate("/result?status=approved")}>
            {t("common.done")}
          </Button>
        }
      >
        <div className="stack-lg">
          <div>
            <h1 className="t-display-lg">{t("keep.savedTitle")}</h1>
            <p className={`t-body-lg ${s.lede}`}>
              {saved.how === "passkey" ? t("keep.savedPasskey") : saved.sent ? t("keep.savedEmail") : t("keep.savedLink")}
            </p>
          </div>
          {saved.how === "link" && !saved.sent ? (
            <Card tone="sage">
              <p className={`t-small ${s.link}`}>{saved.url}</p>
            </Card>
          ) : null}
          <p className={`t-small ${s.note}`}>
            <Icon name="lock" size={16} aria-hidden="true" />
            {saved.how === "passkey" ? t("keep.nobody") : t("keep.anyone")}
          </p>
        </div>
      </JourneyShell>
    );
  }

  const claims = Object.keys(credential.claims);

  return (
    <JourneyShell
      footer={
        <div className="stack-sm">
          {passkeys ? (
            <Button block loading={busy === "passkey"} disabled={busy !== ""} onClick={savePasskey}>
              {t("keep.savePhone")}
            </Button>
          ) : null}
          <Button
            block
            variant={passkeys ? "secondary" : "primary"}
            loading={busy === "link"}
            disabled={busy !== ""}
            onClick={saveLink}
          >
            {t("keep.emailLink")}
          </Button>
          <Button block variant="tertiary" disabled={busy !== ""} onClick={() => navigate("/result?status=approved")}>
            {t("keep.noThanks")}
          </Button>
        </div>
      }
    >
      <div className="stack-lg">
        <div>
          <h1 className="t-display-lg">{t("keep.title")}</h1>
          <p className={`t-body-lg ${s.lede}`}>{t("keep.lede")}</p>
        </div>

        <Card tone="sage">
          <p className={`t-caption ${s.heading}`}>{t("keep.holds")}</p>
          <ul className={s.claims}>
            {claims.map((claim) => (
              <li key={claim} className={s.claim}>
                <span className="t-small">{fieldLabel(claim)}</span>
                <span className="t-body-strong">{credential.claims[claim]}</span>
              </li>
            ))}
          </ul>
          <p className={`t-small ${s.only}`}>{t("keep.nothingElse")}</p>
        </Card>

        <p className={`t-small ${s.note}`}>
          <Icon name="lock" size={16} aria-hidden="true" />
          {t("keep.onlyYou")}
        </p>

        {error ? (
          <p className={`t-small ${s.note}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            {error}
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
