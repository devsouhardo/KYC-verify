import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import {
  Bento,
  Cell,
  OUTCOME_COLOR,
  SegmentBar,
  SkeletonTiles,
  StatTile,
  type Segment,
} from "../../components/dashboard";
import { api, isApiError } from "../../lib/api";
import s from "./Overview.module.css";

/** The counters worth a headline tile, in reading order. Everything else the
    API reports still shows up below — a new metric never goes invisible. */
const HEADLINE: { key: string; label: string; dot?: string }[] = [
  { key: "sessions_created", label: "Verifications started" },
  { key: "decisions_approved", label: "Approved", dot: OUTCOME_COLOR.approved },
  { key: "decisions_review", label: "Sent to review", dot: OUTCOME_COLOR.review },
  { key: "decisions_declined", label: "Declined", dot: OUTCOME_COLOR.rejected },
];

function humanize(key: string): string {
  return key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

/** This month's activity, straight from /d/insights. The API aggregates per
    calendar month, so that is exactly what this page claims to show. */
export function Overview() {
  const [usage, setUsage] = useState<Record<string, number> | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setUsage(null);
    try {
      const res = await api.insights();
      setUsage(res.usage);
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load usage.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const decided = usage
    ? (["approved", "review", "declined"] as const)
        .map((k) => ({ k, v: usage[`decisions_${k}`] ?? 0 }))
        .filter((x) => x.v > 0)
    : [];
  const mix: Segment[] = decided.map(({ k, v }) => ({
    key: k,
    label: k === "review" ? "In review" : k === "declined" ? "Declined" : "Approved",
    value: v,
    color: OUTCOME_COLOR[k === "declined" ? "rejected" : k],
  }));

  const extras = usage
    ? Object.entries(usage).filter(([k]) => !HEADLINE.some((h) => h.key === k))
    : [];

  return (
    <DashboardShell
      title="Overview"
      actions={
        <Button variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      {error ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load usage"
          body={error}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : !usage ? (
        <SkeletonTiles />
      ) : (
        <>
          <p className={`t-caption ${s.period}`}>This calendar month</p>

          <div className={s.blocks}>
          <Bento>
            {HEADLINE.map((h, i) => (
              <Cell key={h.key} span={3} tone={i === 0 ? "forest" : "default"}>
                <StatTile label={h.label} value={usage[h.key] ?? 0} dot={h.dot} />
              </Cell>
            ))}
          </Bento>

          <Bento>
            <Cell span={7} title="Decision mix">
              {mix.length ? (
                <SegmentBar segments={mix} />
              ) : (
                <p className="t-caption">No decisions yet this month.</p>
              )}
            </Cell>
            <Cell span={5} title="Next steps">
              <div className={s.links}>
                <Link className="btn btn--primary btn--block" to="/dashboard/create">
                  Create a verification link
                </Link>
                <Link className="btn btn--secondary btn--block" to="/dashboard/review">
                  Open the review queue
                </Link>
              </div>
            </Cell>
          </Bento>

          {extras.length ? (
            <Bento>
              {extras.map(([key, value]) => (
                <Cell key={key} span={3}>
                  <StatTile small label={humanize(key)} value={value} />
                </Cell>
              ))}
            </Bento>
          ) : null}
          </div>
        </>
      )}
    </DashboardShell>
  );
}
