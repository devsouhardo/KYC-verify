import { useSearchParams } from "react-router-dom";
import { Icon } from "../../components/Icon";
import s from "./Terminal.module.css";

/** Session unavailable (`session-unavailable`). Terminal, humane dead-end for an
    invalid, expired, or already-used link. `?reason=expired|used` tailors the
    copy; anything else reads as invalid/tampered. */
export function SessionUnavailable() {
  const [params] = useSearchParams();
  const reason = params.get("reason");
  // No session resolved here, so there's no business name to use — stay neutral.
  const business = "the business that sent you this link";

  const title =
    reason === "expired" ? "This link has expired"
    : reason === "used" ? "This verification is already done"
    : reason === "missing" ? "Open your verification link"
    : "This link isn't valid";
  const body =
    reason === "missing" ? "This page needs the personal verification link you were sent. Open that link to start."
    : reason === "expired" ? `This verification link has expired. Ask ${business} for a new link.`
    : reason === "used" ? `This link was already used to complete a verification. If you need to verify again, ask ${business} for a new link.`
    : `This verification link is no longer valid. Ask ${business} for a new one.`;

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
      <p className={`t-small ${s.muted}`}>You can safely close this page.</p>
    </main>
  );
}
