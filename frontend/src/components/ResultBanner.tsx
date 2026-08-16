import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

type ResultStatus = "approved" | "rejected" | "review";

const SEAL: Record<ResultStatus, IconName> = {
  approved: "shieldCheck", // reserved verified glyph — distinct from the lime brand check
  rejected: "x",
  review: "search",
};

/** The outcome moment. Approved = forest card + lime seal that stamps in + a calm
    lime ring (motion.css); never colour alone — the seal glyph carries state too. */
export function ResultBanner({
  status,
  title,
  body,
  children,
}: {
  status: ResultStatus;
  title: string;
  body?: string;
  children?: ReactNode;
}) {
  return (
    <div className={`result result--${status}`} role="status">
      <div className="result__seal" aria-hidden="true">
        <Icon name={SEAL[status]} size={34} strokeWidth={2.6} />
      </div>
      <h1 className="result__title t-display-lg">{title}</h1>
      {body ? <p className="result__body t-body-lg">{body}</p> : null}
      {children ? <div className="result__actions">{children}</div> : null}
    </div>
  );
}
