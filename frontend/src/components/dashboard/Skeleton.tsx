import s from "./dashboard.module.css";

/** A single shimmer block. Pass width/height as CSS values. */
export function Skeleton({ w = "100%", h = 16, r }: { w?: string | number; h?: string | number; r?: string }) {
  return <span className={s.sk} style={{ display: "block", width: w, height: h, borderRadius: r }} aria-hidden="true" />;
}

/** Skeleton stand-in for a stat-tile row while a dashboard loads. */
export function SkeletonTiles({ count = 4 }: { count?: number }) {
  return (
    <div className={s.skBentoRow} aria-hidden="true">
      {Array.from({ length: count }).map((_, i) => (
        <span key={i} className={`${s.sk} ${s.skTile}`} />
      ))}
    </div>
  );
}

/** Skeleton stand-in for a data table. */
export function SkeletonTable({ rows = 6 }: { rows?: number }) {
  return (
    <div className={s.skTable} aria-hidden="true" aria-busy="true">
      {Array.from({ length: rows }).map((_, i) => (
        <span key={i} className={`${s.sk} ${s.skTableRow}`} />
      ))}
    </div>
  );
}
