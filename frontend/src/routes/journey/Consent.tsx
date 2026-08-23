import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Field } from "../../components/Field";
import { Icon, type IconName } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import { collectSignals } from "../../lib/signals";
import s from "./Consent.module.css";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function Consent() {
  const navigate = useNavigate();
  const [agreed, setAgreed] = useState(false);
  const [notify, setNotify] = useState(false);
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const business = "the business that sent you here";
  const emailValid = EMAIL_RE.test(email);

  const facts: { icon: IconName; label: string; detail: string }[] = [
    { icon: "id", label: "What we collect", detail: "A photo of your ID and a short selfie." },
    { icon: "aim", label: "Why", detail: `Only to confirm it's really you for ${business}.` },
    { icon: "lock", label: "How it's kept", detail: "Encrypted, kept only as long as needed for this verification." },
    { icon: "eye", label: "Who sees it", detail: `${business} and the team that verifies you — no one else.` },
  ];

  // Consent is the auditable artifact that opens the session — it must land
  // before anything is captured, so a failure here stops the flow visibly.
  // The device hints ride along with it and only with it: they are collected
  // on the agree path, under the consent this same call records.
  async function agree() {
    setBusy(true);
    setError(false);
    try {
      await api.consent(collectSignals(), notify && emailValid ? email : undefined);
      navigate("/permission");
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  /** Declining is a first-class outcome: the customer is told, nothing else
      is collected, and the applicant gets a clean dead end. */
  async function decline() {
    setBusy(true);
    try {
      await api.abandon();
    } catch {
      /* the dead-end screen is honest either way */
    }
    navigate("/result?status=abandoned_consent", { replace: true });
  }

  return (
    <JourneyShell
      onBack={() => navigate("/welcome")}
      footer={
        <div className="stack-sm">
          <Button
            block
            loading={busy}
            disabled={!agreed || (notify && !emailValid)}
            aria-describedby={!agreed ? "consent-hint" : undefined}
            onClick={agree}
          >
            Agree &amp; continue
          </Button>
          <Button block variant="tertiary" disabled={busy} onClick={decline}>
            I don&apos;t want to continue
          </Button>
        </div>
      }
    >
      <div className="stack-lg">
        <div>
          <h1 className="t-display-lg">Your privacy</h1>
          <p className={`t-body-lg ${s.lede}`}>
            To verify you, we&apos;ll use a photo of your ID and a short selfie. Here&apos;s exactly
            what that means.
          </p>
        </div>

        <Card tone="sage">
          <ul className={`${s.facts} stagger`}>
            {facts.map((f) => (
              <li key={f.label} className={s.fact}>
                <span className="icon-chip" aria-hidden="true">
                  <Icon name={f.icon} size={22} />
                </span>
                <span className={s.factText}>
                  <span className={`t-body-strong ${s.factLabel}`}>{f.label}</span>
                  <span className={`t-small ${s.factDetail}`}>{f.detail}</span>
                </span>
              </li>
            ))}
          </ul>
        </Card>

        <details className={s.disclosure}>
          <summary className={s.summary}>
            <span>See how we handle your data</span>
            <Icon name="chevronDown" size={18} className={s.chev} />
          </summary>
          <p className={`t-small ${s.disclosureBody}`}>
            Your images are processed to check that your ID is genuine and that the selfie matches
            it. They are encrypted in transit and at rest, used only for this verification, and
            kept only as long as needed for it and any legal record-keeping. We never sell your
            data or use it for anything else.
          </p>
        </details>

        <label className={s.consentBox}>
          <span className={s.control}>
            <input
              type="checkbox"
              className={s.consentInput}
              checked={agreed}
              onChange={(e) => setAgreed(e.target.checked)}
            />
            <span className={s.checkMark} aria-hidden="true">
              <Icon name="check" size={16} strokeWidth={2.5} />
            </span>
          </span>
          <span className="t-body">
            I agree to my ID and selfie being used to verify my identity.
          </span>
        </label>

        <label className={s.consentBox}>
          <span className={s.control}>
            <input
              type="checkbox"
              className={s.consentInput}
              checked={notify}
              onChange={(e) => setNotify(e.target.checked)}
            />
            <span className={s.checkMark} aria-hidden="true">
              <Icon name="check" size={16} strokeWidth={2.5} />
            </span>
          </span>
          <span className="t-body">
            Email me when a decision is ready — then I can close this and come back later.
          </span>
        </label>

        {notify ? (
          <Field
            label="Email address"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            hint="Only used to tell you the result."
          />
        ) : null}

        {!agreed ? (
          <p id="consent-hint" className={`t-small ${s.hint}`}>
            <Icon name="info" size={16} aria-hidden="true" />
            Tick the box above to continue.
          </p>
        ) : null}

        {error ? (
          <p className={`t-small ${s.hint}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            We couldn&apos;t record your consent. Check your connection and try again.
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
