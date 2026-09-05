import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Icon } from "../../components/Icon";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import { SecuredFooter } from "../../components/SecuredFooter";
import { TenantLogo } from "../../components/TenantLogo";
import { api } from "../../lib/api";
import type { SessionStatus } from "../../lib/api";
import { isInAppWebview } from "../../lib/device";
import { localeForSession, setLocale, useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./Resolve.module.css";

/** Where an applicant belongs given the session's server-side status. Resume is
    a pure function of what the server says — the client never remembers where
    it left off. A fast pass (G6.5) has no document leg, so the one status it
    shares with a full verification routes somewhere else. */
export function routeForStatus(status: SessionStatus, mode: "full" | "fast_pass" = "full"): string {
  switch (status) {
    case "created":
      return "/welcome";
    case "doc_captured":
    case "extraction_failed":
      return mode === "fast_pass" ? "/disclose" : "/document";
    case "extracting":
      return "/extracting";
    case "face_pending":
      return "/selfie";
    case "deciding":
      return "/selfie";
    default:
      return `/result?status=${status}`;
  }
}

/** Session link landing. Validates the token, learns the level's documents and
    the applicant's current step, then hands off. No controls: the only job here
    is a calm branded wait. */
export function ResolveSession() {
  const navigate = useNavigate();
  const t = useT();

  useEffect(() => {
    // No token at all: nothing to verify. Say so rather than failing a call.
    if (!journey.token) {
      journey.emit("error", { code: "unavailable" });
      navigate("/unavailable?reason=missing", { replace: true });
      return;
    }
    // In-app webviews can't run getUserMedia — send to the copy-link screen
    // before touching any session state. The SDK host page gets told so it can
    // offer its own "open in browser" affordance.
    if (isInAppWebview()) {
      journey.emit("error", { code: "unsupported_browser" });
      navigate("/unsupported", { replace: true });
      return;
    }
    let cancelled = false;
    api
      .session()
      .then(async (boot) => {
        if (cancelled) return;
        await setLocale(localeForSession(boot.locale)); // words before the first screen, not after
        journey.emit("ready", { status: boot.status });
        navigate(routeForStatus(boot.status, boot.mode ?? "full"), { replace: true });
      })
      .catch(() => {
        if (cancelled) return;
        journey.emit("error", { code: "unavailable" });
        navigate("/unavailable", { replace: true });
      });
    return () => {
      cancelled = true;
    };
  }, [navigate]);

  return (
    <main className={s.splash}>
      <TenantLogo />

      <div className={s.hero}>
        {/* Security motif — decorative; the headline already names "secure". */}
        <span className="motif-hero motif-hero--forest">
          <Icon name="shieldCheck" size={40} />
        </span>
        <div className={s.copy}>
          <h1 className={`t-display-lg ${s.heading}`}>{t("resolve.title")}</h1>
          {/* ProcessingIndicator carries the aria-live announcement + reduced-motion fallback. */}
          <ProcessingIndicator label={t("resolve.wait")} />
        </div>
      </div>

      <SecuredFooter />
    </main>
  );
}
