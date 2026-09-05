import { useSearchParams } from "react-router-dom";
import { Icon } from "../../components/Icon";
import { useT } from "../../lib/i18n";
import s from "./Terminal.module.css";

/** Session unavailable (`session-unavailable`). Terminal, humane dead-end for an
    invalid, expired, or already-used link. `?reason=expired|used` tailors the
    copy; anything else reads as invalid/tampered. */
export function SessionUnavailable() {
  const [params] = useSearchParams();
  const reason = params.get("reason");
  const t = useT();
  // No session resolved here, so there's no business name to use — stay neutral.
  const business = t("unavailable.business");

  const title =
    reason === "expired" ? t("unavailable.expiredTitle")
    : reason === "used" ? t("unavailable.usedTitle")
    : reason === "missing" ? t("unavailable.missingTitle")
    : t("unavailable.invalidTitle");
  const body =
    reason === "missing" ? t("unavailable.missingBody")
    : reason === "expired" ? t("unavailable.expiredBody", { business })
    : reason === "used" ? t("unavailable.usedBody", { business })
    : t("unavailable.invalidBody", { business });

  return (
    <main className="page page--center">
      <span className="motif-hero" aria-hidden="true">
        <Icon name="linkOff" size={38} />
      </span>
      <div className={`stack-sm ${s.copy}`}>
        {/* Announced on load; distinguishes a bad link from a service outage in words. */}
        <h1 className="t-display-lg" role="status">
          {title}
        </h1>
        <p className="t-body-lg">{body}</p>
      </div>
      <p className={`t-small ${s.muted}`}>{t("common.closePage")}</p>
    </main>
  );
}
