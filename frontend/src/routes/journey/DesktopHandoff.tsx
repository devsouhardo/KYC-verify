import { useEffect, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import { SecuredFooter } from "../../components/SecuredFooter";
import { TenantLogo } from "../../components/TenantLogo";
import { api, isTerminal, type SessionStatus } from "../../lib/api";
import { useIsDesktop } from "../../lib/device";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./DesktopHandoff.module.css";

const POLL_MS = 2500;
const MAX_ERRORS = 3;

/** The phone opens the SAME session this page is watching. A non-default API
    base (a `?api=` override from a dev or staging entry) travels with the link
    so the hop to the phone doesn't lose the backend. */
function phoneLink(): string {
  const base = `${window.location.origin}/s/${encodeURIComponent(journey.token)}`;
  const isDefault = journey.apiBase === `${window.location.origin}/api`;
  return isDefault ? base : `${base}?api=${encodeURIComponent(journey.apiBase)}`;
}

export function DesktopHandoff() {
  const navigate = useNavigate();
  const isDesktop = useIsDesktop();
  const [status, setStatus] = useState<SessionStatus | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const t = useT();
  const STEPS = [t("handoff.step1"), t("handoff.step2"), t("handoff.step3")];

  // Poll the real backend session — the phone drives, this page only watches.
  // Neither device decides the outcome locally.
  useEffect(() => {
    if (!isDesktop || !journey.token) return;
    let active = true;
    let timer: number | undefined;
    let errors = 0;

    const tick = async () => {
      try {
        const boot = await api.session();
        if (!active) return;
        errors = 0;
        setStatus(boot.status);
        if (!isTerminal(boot.status)) timer = window.setTimeout(tick, POLL_MS);
      } catch {
        if (!active) return;
        errors += 1;
        if (errors >= MAX_ERRORS) setError(true);
        else timer = window.setTimeout(tick, POLL_MS);
      }
    };
    void tick();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [isDesktop, attempt]);

  useEffect(() => {
    if (status && isTerminal(status)) {
      const t = window.setTimeout(() => navigate(`/result?status=${status}`, { replace: true }), 900);
      return () => window.clearTimeout(t);
    }
  }, [status, navigate]);

  // Phones never see a QR — they run the flow directly.
  if (!isDesktop) return <Navigate to="/welcome" replace />;

  if (error) {
    return (
      <div className="page page--center">
        <EmptyState
          icon="linkOff"
          title={t("common.cantReach")}
          body={t("common.checkConnection")}
          action={<Button onClick={() => { setError(false); setAttempt((a) => a + 1); }}>{t("common.tryAgain")}</Button>}
        />
      </div>
    );
  }

  const url = phoneLink();
  const settled = status !== null && isTerminal(status);
  const working = status === "extracting" || status === "deciding";

  return (
    <div className="page page--center">
      <TenantLogo />

      <span className="motif-hero" aria-hidden="true">
        <Icon name="phone" size={38} />
      </span>

      <div className={s.intro}>
        <h1 className="t-display-lg">{t("handoff.title")}</h1>
        <p className={`t-body ${s.lead}`}>{t("handoff.lede")}</p>
      </div>

      <div className={s.qr}>
        <QRCodeSVG value={url} size={184} fgColor="#163300" bgColor="#ffffff" level="M" />
      </div>

      <ol className={`steplist stagger ${s.steps}`}>
        {STEPS.map((step, i) => (
          <li key={step} className="steplist__item">
            <span className="steplist__num" aria-hidden="true">
              {i + 1}
            </span>
            <span className="steplist__title t-small">{step}</span>
          </li>
        ))}
      </ol>

      {/* Still NEUTRAL while settled — the verdict belongs to /result, not here. */}
      <div className={s.status} role="status" aria-live="polite">
        {settled ? (
          <span className={s.done}>
            <Icon name="arrowRight" size={16} />
            <span className={s.doneLabel}>{t("handoff.finished")}</span>
          </span>
        ) : working ? (
          <ProcessingIndicator label={t("handoff.verifying")} />
        ) : (
          <span className={s.waiting}>
            <span className={s.dot} aria-hidden="true" />
            <span className="t-small">{t("handoff.waiting")}</span>
          </span>
        )}
      </div>

      <div className={s.fallback}>
        <span className="t-caption">{t("handoff.orOpen")}</span>
        <code className={`t-mono ${s.url}`}>{url}</code>
      </div>

      <SecuredFooter />
    </div>
  );
}
