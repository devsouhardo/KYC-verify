import type { ReactNode } from "react";
import s from "./dashboard.module.css";

export interface Segment {
  key: string;
  label: string;
  value: number;
  color: string;
}

/** SVG donut with a centre figure. Pure SVG, no deps. */
export function Donut({
  segments,
  size = 168,
  thickness = 20,
  center,
  caption,
}: {
  segments: Segment[];
  size?: number;
  thickness?: number;
  center: ReactNode;
  caption?: ReactNode;
}) {
  const total = segments.reduce((a, b) => a + b.value, 0) || 1;
  const r = (size - thickness) / 2;
  const c = 2 * Math.PI * r;
  let offset = 0;
  return (
    <div className={s.donut} style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label="Outcome mix">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--canvas-soft)" strokeWidth={thickness} />
        {segments.map((seg) => {
          const frac = seg.value / total;
          const dash = frac * c;
          const el = (
            <circle
              key={seg.key}
              cx={size / 2}
              cy={size / 2}
              r={r}
              fill="none"
              stroke={seg.color}
              strokeWidth={thickness}
              strokeDasharray={`${dash} ${c - dash}`}
              strokeDashoffset={-offset}
              strokeLinecap={frac > 0 && frac < 1 ? "butt" : "round"}
              transform={`rotate(-90 ${size / 2} ${size / 2})`}
            />
          );
          offset += dash;
          return el;
        })}
      </svg>
      <div className={s.donutCenter}>
        <span className={s.donutBig}>{center}</span>
        {caption ? <span className={s.donutSmall}>{caption}</span> : null}
      </div>
    </div>
  );
}

export function Legend({ segments, total }: { segments: Segment[]; total: number }) {
  const denom = total || 1;
  return (
    <div className={s.legend}>
      {segments.map((seg) => (
        <div key={seg.key} className={s.legendRow}>
          <span className={s.legendSwatch} style={{ background: seg.color }} aria-hidden="true" />
          <span className={s.legendLabel}>{seg.label}</span>
          <span className={s.legendVal}>
            {seg.value} · {Math.round((seg.value / denom) * 100)}%
          </span>
        </div>
      ))}
    </div>
  );
}

/** Horizontal stacked bar with a wrapped legend below. */
export function SegmentBar({ segments }: { segments: Segment[] }) {
  const total = segments.reduce((a, b) => a + b.value, 0) || 1;
  return (
    <div>
      <div className={s.segbar}>
        {segments
          .filter((seg) => seg.value > 0)
          .map((seg) => (
            <div
              key={seg.key}
              className={s.segbarSeg}
              style={{ width: `${(seg.value / total) * 100}%`, background: seg.color }}
              title={`${seg.label}: ${seg.value}`}
            />
          ))}
      </div>
      <div className={s.segLegend}>
        {segments.map((seg) => (
          <span key={seg.key} className={s.segLegendItem}>
            <span className={s.legendSwatch} style={{ background: seg.color }} aria-hidden="true" />
            {seg.label} <strong>{seg.value}</strong>
          </span>
        ))}
      </div>
    </div>
  );
}

/** Tiny bar chart of a per-day metric; the highest day(s) render in lime.
    `count` names the volume use this was built for; `ariaLabel` lets other
    per-day metrics (pass rate, latency) reuse it under their own name rather
    than misreporting "Sessions per day". */
export function Sparkbars({
  data,
  height = 72,
  ariaLabel = "Sessions per day",
}: {
  data: Array<{ label: string; count: number; key: string }>;
  height?: number;
  ariaLabel?: string;
}) {
  const max = Math.max(1, ...data.map((d) => d.count));
  const first = data[0]?.label ?? "";
  const last = data[data.length - 1]?.label ?? "";
  return (
    <div>
      <div className={s.spark} style={{ height }} role="img" aria-label={ariaLabel}>
        {data.map((d) => (
          <div
            key={d.key}
            className={`${s.sparkBar} ${d.count === max && max > 0 ? s.sparkBarPeak : ""}`}
            style={{ height: `${(d.count / max) * 100}%` }}
            title={`${d.key}: ${d.count}`}
          />
        ))}
      </div>
      <div className={s.sparkAxis}>
        <span>{first}</span>
        <span>{last}</span>
      </div>
    </div>
  );
}

export interface BreakItem {
  key: string;
  label: string;
  flag?: string;
  count: number;
  share: number;
  color?: string; // overrides the default neutral fill (e.g. risk bands)
  dot?: boolean; // render the colour as a leading dot instead of tinting the bar
}

export function BreakdownBars({ items, empty }: { items: BreakItem[]; empty?: ReactNode }) {
  if (items.length === 0) return <p className="t-small">{empty ?? "Nothing to show yet."}</p>;
  return (
    <div className={s.breakdown}>
      {items.map((it) => (
        <div key={it.key} className={s.breakRow} title={`${it.label}: ${it.count} (${Math.round(it.share * 100)}%)`}>
          <div className={s.breakHead}>
            <span className={s.breakLabel}>
              {it.dot && it.color ? (
                <span className={s.legendSwatch} style={{ background: it.color, borderRadius: "3px" }} aria-hidden="true" />
              ) : it.flag ? (
                <span className={s.breakFlag} aria-hidden="true">{it.flag}</span>
              ) : null}
              <span>{it.label}</span>
            </span>
            <span className={s.breakVal}>{it.count}</span>
          </div>
          <div className={s.breakTrack}>
            <div
              className={s.breakFill}
              style={{ width: `${Math.max(6, it.share * 100)}%`, ...(it.color && !it.dot ? { background: it.color, opacity: 1 } : {}) }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Risk score as a compact meter + number, for table cells. */
export function RiskChip({ score }: { score: number }) {
  const pct = Math.round(score * 100);
  const color = score >= 0.67 ? "var(--negative)" : score >= 0.34 ? "var(--warning)" : "var(--positive)";
  return (
    <span className={s.riskChip}>
      <span className={s.riskMeter}>
        <span className={s.riskMeterFill} style={{ width: `${Math.max(6, pct)}%`, background: color }} />
      </span>
      {pct}
    </span>
  );
}
