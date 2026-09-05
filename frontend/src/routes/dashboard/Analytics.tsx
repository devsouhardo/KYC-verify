import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import {
  Bento,
  BreakdownBars,
  Cell,
  Legend,
  OUTCOME_COLOR,
  SegmentBar,
  SkeletonTable,
  SkeletonTiles,
  Sparkbars,
  StatTile,
  type BreakItem,
  type Segment,
} from "../../components/dashboard";
import {
  api,
  isApiError,
  type AnalyticsDecisionMixPoint,
  type AnalyticsDocMixPoint,
  type AnalyticsLatencyPoint,
  type AnalyticsRiskPoint,
  type AnalyticsSummaryPoint,
  type DocumentOption,
} from "../../lib/api";
import { documentLabel } from "../../lib/documents";
import { formatPercent } from "../../lib/format";
import s from "./Analytics.module.css";

const RANGES = [
  { value: 7, label: "7 days" },
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days" },
];


/** Ordinal, not nominal — swapping this order would change its meaning, so
    (dataviz skill) it's the one place a 5-step severity ramp is legal. Reuses
    RiskChip's own low/mid/high thresholds against the bucket midpoint, so a
    single session's risk chip and this aggregate use the same cut points. */
const RISK_BUCKETS = ["0.0-0.2", "0.2-0.4", "0.4-0.6", "0.6-0.8", "0.8-1.0"];

function riskBucketColor(bucket: string): string {
  const [lo, hi] = bucket.split("-").map(Number);
  const mid = (lo + hi) / 2;
  return mid >= 0.67 ? "var(--negative)" : mid >= 0.34 ? "var(--warning-deep)" : "var(--positive)";
}

function mean(values: Array<number | null | undefined>): number | null {
  const nums = values.filter((v): v is number => v != null);
  return nums.length ? nums.reduce((a, b) => a + b, 0) / nums.length : null;
}

/** Sums a per-day-per-category series into one period total per category,
    the shape all three mix endpoints (doc-mix, decision-mix, risk-distribution)
    share. */
function totalsByCategory<T extends { count: number }>(rows: T[], key: keyof T): Map<string, number> {
  const totals = new Map<string, number>();
  for (const row of rows) {
    const category = String(row[key]);
    totals.set(category, (totals.get(category) ?? 0) + row.count);
  }
  return totals;
}

/** Analytics over the G10.1 rollups: volume/pass-rate/latency trends, and
    document/decision/risk breakdowns for the period. One filter (day range)
    scopes every chart on the page (dataviz skill: one filter row above
    everything, never per-chart filters). Charts reuse the shared donut/bar/
    spark primitives in components/dashboard — nothing here draws its own SVG. */
export function Analytics() {
  const [days, setDays] = useState(30);
  const [summary, setSummary] = useState<AnalyticsSummaryPoint[] | null>(null);
  const [latency, setLatency] = useState<AnalyticsLatencyPoint[] | null>(null);
  const [docMix, setDocMix] = useState<AnalyticsDocMixPoint[] | null>(null);
  const [decisionMix, setDecisionMix] = useState<AnalyticsDecisionMixPoint[] | null>(null);
  const [risk, setRisk] = useState<AnalyticsRiskPoint[] | null>(null);
  // Registry names for the document mix; a failed load humanises the ids.
  const [catalogue, setCatalogue] = useState<DocumentOption[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.documentCatalogue().then(setCatalogue, () => setCatalogue([]));
  }, []);

  const load = useCallback(async () => {
    setError(null);
    setSummary(null);
    try {
      const [s1, s2, s3, s4, s5] = await Promise.all([
        api.analyticsSummary(days),
        api.analyticsLatency(days),
        api.analyticsDocMix(days),
        api.analyticsDecisionMix(days),
        api.analyticsRiskDistribution(days),
      ]);
      setSummary(s1);
      setLatency(s2);
      setDocMix(s3);
      setDecisionMix(s4);
      setRisk(s5);
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load analytics.");
      setSummary([]);
    }
  }, [days]);

  useEffect(() => {
    void load();
  }, [load]);

  const totalVolume = useMemo(() => (summary ?? []).reduce((a, d) => a + d.volume, 0), [summary]);
  const avgPassRate = useMemo(() => mean((summary ?? []).map((d) => d.pass_rate)), [summary]);
  const avgP50 = useMemo(() => mean((latency ?? []).map((d) => d.p50_ms)), [latency]);
  const avgP95 = useMemo(() => mean((latency ?? []).map((d) => d.p95_ms)), [latency]);

  const decisionSegments: Segment[] = useMemo(() => {
    const totals = totalsByCategory(decisionMix ?? [], "decision");
    return (["approved", "review", "declined"] as const)
      .map((k) => ({
        key: k,
        label: k === "review" ? "In review" : k === "declined" ? "Declined" : "Approved",
        value: totals.get(k) ?? 0,
        color: OUTCOME_COLOR[k === "declined" ? "rejected" : k],
      }))
      .filter((seg) => seg.value > 0);
  }, [decisionMix]);
  const decisionTotal = decisionSegments.reduce((a, b) => a + b.value, 0);

  const docItems: BreakItem[] = useMemo(() => {
    const totals = totalsByCategory(docMix ?? [], "doc_type");
    const total = [...totals.values()].reduce((a, b) => a + b, 0) || 1;
    return [...totals.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([key, count]) => ({ key, label: documentLabel(catalogue, key), count, share: count / total }));
  }, [docMix, catalogue]);

  const riskItems: BreakItem[] = useMemo(() => {
    const totals = totalsByCategory(risk ?? [], "bucket");
    const total = [...totals.values()].reduce((a, b) => a + b, 0) || 1;
    return RISK_BUCKETS.filter((b) => totals.has(b)).map((bucket) => ({
      key: bucket,
      label: bucket,
      count: totals.get(bucket) ?? 0,
      share: (totals.get(bucket) ?? 0) / total,
      color: riskBucketColor(bucket),
    }));
  }, [risk]);

  const volumeSpark = (summary ?? []).map((d) => ({ key: d.date, label: d.date.slice(5), count: d.volume }));
  const passRateSpark = (summary ?? []).filter((d) => d.pass_rate != null).map((d) => ({ key: d.date, label: d.date.slice(5), count: Math.round((d.pass_rate ?? 0) * 100) }));
  const p50Spark = (latency ?? []).filter((d) => d.p50_ms != null).map((d) => ({ key: d.date, label: d.date.slice(5), count: Math.round(d.p50_ms ?? 0) }));
  const p95Spark = (latency ?? []).filter((d) => d.p95_ms != null).map((d) => ({ key: d.date, label: d.date.slice(5), count: Math.round(d.p95_ms ?? 0) }));

  return (
    <DashboardShell
      title="Analytics"
      actions={
        <Button variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      <div className={s.filters} role="tablist" aria-label="Date range">
        {RANGES.map((r) => (
          <button
            key={r.value}
            type="button"
            role="tab"
            aria-selected={days === r.value}
            className={`${s.chip} ${days === r.value ? s.chipActive : ""}`}
            onClick={() => setDays(r.value)}
          >
            {r.label}
          </button>
        ))}
      </div>

      {error ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load analytics"
          body={error}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : !summary ? (
        <>
          <SkeletonTiles />
          <SkeletonTable />
        </>
      ) : (
        <div className={s.blocks}>
          <Bento>
            <Cell span={3}>
              <StatTile label="Verifications" value={totalVolume} foot={`last ${days} days`} />
            </Cell>
            <Cell span={3}>
              <StatTile label="Pass rate" value={avgPassRate != null ? formatPercent(avgPassRate) : "—"} foot="daily average" />
            </Cell>
            <Cell span={3}>
              <StatTile label="Median latency" value={avgP50 != null ? `${Math.round(avgP50 / 1000)}s` : "—"} foot="p50, daily average" />
            </Cell>
            <Cell span={3}>
              <StatTile label="Tail latency" value={avgP95 != null ? `${Math.round(avgP95 / 1000)}s` : "—"} foot="p95, daily average" />
            </Cell>
          </Bento>

          <Bento>
            <Cell span={4} title="Volume">
              {volumeSpark.length ? <Sparkbars data={volumeSpark} /> : <p className="t-caption">No sessions yet.</p>}
            </Cell>
            <Cell span={4} title="Pass rate">
              {passRateSpark.length ? (
                <Sparkbars data={passRateSpark} ariaLabel="Pass rate per day" />
              ) : (
                <p className="t-caption">No decided sessions yet.</p>
              )}
            </Cell>
            <Cell span={4} title="Latency (ms)">
              {p50Spark.length || p95Spark.length ? (
                <div className={s.latencyPair}>
                  <div>
                    <p className={`t-caption ${s.subLabel}`}>p50</p>
                    <Sparkbars data={p50Spark} height={44} ariaLabel="Median latency per day, in milliseconds" />
                  </div>
                  <div>
                    <p className={`t-caption ${s.subLabel}`}>p95</p>
                    <Sparkbars data={p95Spark} height={44} ariaLabel="95th-percentile latency per day, in milliseconds" />
                  </div>
                </div>
              ) : (
                <p className="t-caption">No completed sessions yet.</p>
              )}
            </Cell>
          </Bento>

          <Bento>
            <Cell span={6} title="Decision mix">
              {decisionSegments.length ? (
                <>
                  <SegmentBar segments={decisionSegments} />
                  <div className={s.legendGap}>
                    <Legend segments={decisionSegments} total={decisionTotal} />
                  </div>
                </>
              ) : (
                <p className="t-caption">No decisions in this range.</p>
              )}
            </Cell>
            <Cell span={6} title="Document mix">
              <BreakdownBars items={docItems} empty="No sessions in this range." />
            </Cell>
          </Bento>

          <Bento>
            <Cell span={12} title="Risk distribution" hint="Score bucket · share of scored sessions">
              <BreakdownBars items={riskItems} empty="No risk-scored sessions in this range." />
            </Cell>
          </Bento>
        </div>
      )}
    </DashboardShell>
  );
}
