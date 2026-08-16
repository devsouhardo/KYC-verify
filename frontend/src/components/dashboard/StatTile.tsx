import type { ReactNode } from "react";
import s from "./dashboard.module.css";

/** A single metric. Value sits at the bottom so tiles of differing content align. */
export function StatTile({
  label,
  value,
  dot,
  foot,
  small = false,
}: {
  label: ReactNode;
  value: ReactNode;
  dot?: string; // css colour for the leading status dot
  foot?: ReactNode;
  small?: boolean;
}) {
  return (
    <div className={s.tile}>
      <div className={s.tileTop}>
        {dot ? <span className={s.tileDot} style={{ background: dot }} aria-hidden="true" /> : null}
        <span>{label}</span>
      </div>
      <div className={`${s.tileValue} ${small ? s.tileValueSm : ""}`}>{value}</div>
      {foot ? <div className={s.tileFoot}>{foot}</div> : null}
    </div>
  );
}
