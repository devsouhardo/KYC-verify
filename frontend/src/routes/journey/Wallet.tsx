import { useCallback, useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Field } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { Logo } from "../../components/Logo";
import { Modal } from "../../components/Modal";
import { wallet } from "../../lib/api";
import type { CredentialView } from "../../lib/api";
import { fieldLabel } from "../../lib/format";
import { assert } from "../../lib/webauthn";
import s from "./Wallet.module.css";

/** The holder's own view of their credential (G6.6, direction B3).

    It is reached with a passkey or the emailed link, and belongs to the person
    rather than to any customer: no session token, no tenant, nothing here says
    which company paid for the verification behind it. The per-claim toggles
    are the same control the fast-pass consent screen uses, which is why that
    one was built first. */
export function Wallet() {
  const [params] = useSearchParams();
  const routeParams = useParams();
  const vcId = params.get("vc") ?? "";
  // The emailed link is `/w/<token>?vc=<id>`: the token rides in the path so it
  // never lands in a query string, which is the half of a URL that ends up in
  // referrer headers and access logs (docs/privacy.html makes the same point
  // about the journey token). The query form stays accepted for a link pasted
  // by hand.
  const link = routeParams.link ?? params.get("link") ?? "";

  const [auth, setAuth] = useState<Record<string, unknown> | null>(null);
  const [view, setView] = useState<CredentialView | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  // The code the business asking for the check reads out or shows as a QR. It
  // names them and carries their nonce, which is what stops whatever we hand
  // back from being usable by anybody else (G6.T1).
  const [request, setRequest] = useState("");
  const [presentation, setPresentation] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [gone, setGone] = useState(false);

  const land = useCallback((credential: CredentialView, proof: Record<string, unknown>) => {
    setAuth(proof);
    setView(credential);
    setChosen(Object.keys(credential.claims));
  }, []);

  // A link in the URL is proof on its own, so the wallet opens without a tap.
  // A passkey is not: it needs a gesture, so that path waits for the button.
  useEffect(() => {
    if (!link || !vcId) return;
    const proof = { vc_id: vcId, link };
    wallet
      .open(proof)
      .then((credential) => land(credential, proof))
      // One message for both refusals. The API separates "wrong" from
      // "expired" so an operator can tell them apart in a log; the holder's
      // next step is the same either way, and naming which one it was tells
      // whoever holds a stale link whether a wallet is there.
      .catch(() => setError("This link is no longer valid. Ask for a new one."));
  }, [link, vcId, land]);

  async function openWithPasskey() {
    setBusy(true);
    setError("");
    try {
      const start = await wallet.challenge(vcId);
      const proof = await assert({ challenge: start.challenge, rpId: start.rp_id });
      if (!proof) {
        setError("We couldn't confirm it's you. Try again.");
        setBusy(false);
        return;
      }
      const body = { vc_id: vcId, challenge: start.challenge, ...proof };
      land(await wallet.open(body), body);
    } catch {
      setError("We couldn't confirm it's you. Try again.");
    }
    setBusy(false);
  }

  async function share() {
    if (!auth) return;
    setBusy(true);
    setError("");
    setPresentation(null);
    try {
      const { presentation: token } = await wallet.present(auth, chosen, request.trim());
      setPresentation(token);
    } catch {
      setError("That code didn't work. Ask the business for a new one.");
    }
    setBusy(false);
  }

  async function remove() {
    if (!auth) return;
    setBusy(true);
    try {
      await wallet.remove(auth);
      setGone(true);
    } catch {
      setError("We couldn't delete it. Try again.");
    }
    setBusy(false);
    setConfirming(false);
  }

  function toggle(claim: string) {
    setChosen((prev) => (prev.includes(claim) ? prev.filter((c) => c !== claim) : [...prev, claim]));
  }

  if (gone) {
    return (
      <main className="page page--center">
        <Logo />
        <h1 className="t-display-lg">Deleted</h1>
        <p className="t-body">
          Your ID check is gone and no longer works anywhere. You can safely close this page.
        </p>
      </main>
    );
  }

  // Locked: the passkey gate. Nothing about the credential is shown until the
  // assertion is verified — not even that it exists is worth confirming here.
  if (!view) {
    return (
      <main className="page page--center">
        <Logo />
        <div className={s.gate}>
          <span className="motif-hero motif-hero--forest">
            <Icon name="lock" size={36} />
          </span>
          <h1 className="t-display-lg">Is this you?</h1>
          <p className="t-body">Confirm it&apos;s you and your ID check opens on this phone.</p>
        </div>
        <Button block loading={busy} disabled={!vcId} onClick={openWithPasskey}>
          Confirm it&apos;s you
        </Button>
        {error ? (
          <p className={`t-small ${s.note}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            {error}
          </p>
        ) : null}
      </main>
    );
  }

  const claims = Object.keys(view.claims);

  return (
    <JourneyShell
      footer={
        <div className="stack-sm">
          <Button block loading={busy} disabled={view.revoked || !request.trim()} onClick={share}>
            {chosen.length > 0 ? `Share ${chosen.length === claims.length ? "these" : `${chosen.length}`}` : "Share nothing"}
          </Button>
          <Button block variant="tertiary" disabled={busy} onClick={() => setConfirming(true)}>
            Delete this check
          </Button>
        </div>
      }
    >
      <div className="stack-lg">
        <div>
          <h1 className="t-display-lg">Your ID check</h1>
          <p className={`t-small ${s.stamp}`}>
            <Icon name={view.revoked ? "alert" : "shieldCheck"} size={16} aria-hidden="true" />
            {view.revoked ? "No longer valid" : `Verified · good until ${view.expires_at.slice(0, 10)}`}
          </p>
        </div>

        <Card tone="sage">
          <p className={`t-caption ${s.heading}`}>Choose what to share</p>
          <ul className={s.claims}>
            {claims.map((claim) => {
              const on = chosen.includes(claim);
              return (
                <li key={claim}>
                  <label className={s.claim}>
                    <span className={s.claimText}>
                      <span className="t-body-strong">{fieldLabel(claim)}</span>
                      <span className={`t-small ${s.claimValue}`}>{view.claims[claim]}</span>
                    </span>
                    <span className={s.control}>
                      <input type="checkbox" className={s.input} checked={on} onChange={() => toggle(claim)} />
                      <span className={s.track} aria-hidden="true">
                        <span className={s.knob} />
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        </Card>

        <Card>
          <Field
            label="Code from the business"
            hint="They show it or read it out. What you share back works only for them, once."
            value={request}
            autoComplete="off"
            spellCheck={false}
            onChange={(e) => setRequest(e.target.value)}
          />
        </Card>

        {presentation ? (
          <Card>
            <p className={`t-caption ${s.heading}`}>Show this</p>
            <p className={`t-small ${s.token}`}>{presentation}</p>
            <p className={`t-small ${s.only}`}>
              Good for five minutes, for that one business, and carries only what you ticked.
            </p>
          </Card>
        ) : null}

        <p className={`t-small ${s.note}`}>
          <Icon name="lock" size={16} aria-hidden="true" />
          Your ID photos are not here. Only the details above travel with this check.
        </p>

        {error ? (
          <p className={`t-small ${s.note}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            {error}
          </p>
        ) : null}
      </div>

      <Modal
        open={confirming}
        title="Delete this check?"
        onClose={() => setConfirming(false)}
        footer={
          <div className="stack-sm">
            <Button block loading={busy} onClick={remove}>
              Yes, delete it
            </Button>
            <Button block variant="secondary" onClick={() => setConfirming(false)}>
              Keep it
            </Button>
          </div>
        }
      >
        <p className="t-body">
          It stops working everywhere, straight away. Nobody can restore it, and you would have to
          verify again from scratch.
        </p>
      </Modal>
    </JourneyShell>
  );
}
