import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

/** Teaches the surface, not "nothing here". A single calm glyph in a sage motif,
    not a stock icon-card grid. */
export function EmptyState({
  title,
  body,
  action,
  icon = "info",
}: {
  title: string;
  body?: string;
  action?: ReactNode;
  icon?: IconName;
}) {
  return (
    <div className="empty">
      <span className="motif-hero" aria-hidden="true">
        <Icon name={icon} size={36} />
      </span>
      <p className="empty__title t-h2">{title}</p>
      {body ? <p className="empty__body t-body">{body}</p> : null}
      {action ? <div className="empty__action">{action}</div> : null}
    </div>
  );
}
