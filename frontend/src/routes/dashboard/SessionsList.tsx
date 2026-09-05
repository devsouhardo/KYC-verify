import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { StatusPill } from "../../components/StatusPill";
import {
  Bento,
  Cell,
  OUTCOME_COLOR,
  SegmentBar,
  SkeletonTable,
  SkeletonTiles,
  StatTile,
  type Segment,
} from "../../components/dashboard";
import { api, isApiError, type Assignee, type SessionRow } from "../../lib/api";
import { assigneeLabel } from "../../lib/assignment";
import { formatAge, formatDateTime, statusLabel, statusToPill } from "../../lib/format";
import s from "./SessionsList.module.css";

type Filter = "all" | "approved" | "review" | "declined";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "approved", label: "Approved" },
  { value: "review", label: "In review" },
  { value: "declined", label: "Declined" },
];

/** Human labels for the four-way pill vocabulary, used in the outcome mix. */
const PILL_LABEL = {
  approved: "Approved",
  review: "In review",
  rejected: "Not verified",
  processing: "In progress",
} as const;

const BASE_COLUMNS: Column<SessionRow>[] = [
  {
    key: "reference",
    header: "Reference",
    render: (r) => (
      <span className={s.subjectCell}>
        <span className="t-body-strong">{r.reference || "—"}</span>
        <span className={`t-caption ${s.ref}`}>{r.id}</span>
      </span>
    ),
  },
  { key: "level", header: "Level", render: (r) => <span className="t-body">{r.level}</span> },
  {
    key: "status",
    header: "Status",
    render: (r) => <StatusPill status={statusToPill(r.status)} label={statusLabel(r.status)} />,
  },
];

/** Assignment + SLA age: only meaningful for the review queue, so these are
    spliced in only when it's shown (initialFilter === "review"). The roster
    resolves a uid to the same email the detail view's picker shows. */
const reviewColumns = (roster: Assignee[]): Column<SessionRow>[] => [
  {
    key: "assigned",
    header: "Assigned",
    render: (r) => <span className="t-caption">{assigneeLabel(roster, r.assigned_to)}</span>,
  },
  {
    key: "sla",
    header: "Age",
    render: (r) =>
      r.review ? (
        <span className={r.review.breach ? "pill pill--rejected" : "t-caption"}>
          {r.review.breach ? (
            <span className="pill__glyph" aria-hidden="true">
              ⏱
            </span>
          ) : null}
          <span>{formatAge(r.review.age_hours)}</span>
        </span>
      ) : (
        <span className="t-caption">—</span>
      ),
  },
];

const TAIL_COLUMNS: Column<SessionRow>[] = [
  {
    key: "decided_by",
    header: "Decided by",
    render: (r) => <span className="t-caption">{r.decision?.decided_by ?? "—"}</span>,
  },
  {
    key: "created",
    header: "Created",
    align: "right",
    render: (r) => <span className="t-caption">{r.created_at ? formatDateTime(r.created_at) : "—"}</span>,
  },
];

/** The ops list. Counts are derived from the rows on screen rather than a
    second aggregate call, so the summary can never disagree with the table. */
export function SessionsList({ initialFilter = "all", title = "Sessions" }: { initialFilter?: Filter; title?: string }) {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<Filter>(initialFilter);
  const [rows, setRows] = useState<SessionRow[] | null>(null);
  const [usage, setUsage] = useState<Record<string, number> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [roster, setRoster] = useState<Assignee[]>([]);
  useEffect(() => {
    if (initialFilter === "review") api.assignableTeam().then(setRoster, () => setRoster([]));
  }, [initialFilter]);
  // Assignment + SLA age only earn their place on the dedicated review queue.
  const columns = initialFilter === "review" ? [...BASE_COLUMNS, ...reviewColumns(roster), ...TAIL_COLUMNS] : [...BASE_COLUMNS, ...TAIL_COLUMNS];

  const load = useCallback(async (silent = false) => {
    setError(null);
    if (!silent) setRows(null); // silent refreshes keep the table on screen
    try {
      const [list, insights] = await Promise.all([
        api.listSessions(filter),
        api.insights().catch(() => ({ usage: {} })),
      ]);
      setRows(list);
      setUsage(insights.usage);
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load sessions.");
      setRows([]);
    }
  }, [filter]);

  useEffect(() => {
    void load();
    // G0.9: Firestore listeners are gone — a light poll keeps the ops list
    // near-live on the /d API instead.
    const timer = setInterval(() => void load(true), 10_000);
    return () => clearInterval(timer);
  }, [load]);

  const mix = useMemo<Segment[]>(() => {
    const counts = { approved: 0, review: 0, rejected: 0, processing: 0 };
    (rows ?? []).forEach((r) => counts[statusToPill(r.status)]++);
    return (Object.keys(counts) as (keyof typeof counts)[])
      .filter((k) => counts[k] > 0)
      .map((k) => ({ key: k, label: PILL_LABEL[k], value: counts[k], color: OUTCOME_COLOR[k] }));
  }, [rows]);

  const decided = (rows ?? []).filter((r) => r.decision).length;

  return (
    <DashboardShell
      title={title}
      actions={
        <Button variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      {rows === null ? (
        <>
          <SkeletonTiles />
          <SkeletonTable />
        </>
      ) : (
        <>
          <Bento className={s.summary}>
            <Cell span={4}>
              <StatTile label="Sessions" value={rows.length} foot={`${decided} decided`} />
            </Cell>
            <Cell span={8} title="Outcome mix" className={s.mix}>
              {mix.length ? <SegmentBar segments={mix} /> : <p className="t-caption">Nothing to show yet.</p>}
            </Cell>
          </Bento>

          <div className={s.toolbar}>
            <div className={s.filters} role="tablist" aria-label="Filter by status">
              {FILTERS.map((f) => (
                <button
                  key={f.value}
                  type="button"
                  role="tab"
                  aria-selected={filter === f.value}
                  className={`${s.chip} ${filter === f.value ? s.chipActive : ""}`}
                  onClick={() => setFilter(f.value)}
                >
                  {f.label}
                </button>
              ))}
            </div>
            {usage && Object.keys(usage).length ? (
              <span className={`t-caption ${s.count}`}>
                {Object.entries(usage)
                  .map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`)
                  .join(" · ")}
              </span>
            ) : null}
          </div>

          {error ? (
            <EmptyState
              icon="linkOff"
              title="Couldn't load sessions"
              body={error}
              action={<Button onClick={() => void load()}>Try again</Button>}
            />
          ) : (
            <DataTable
              columns={columns}
              rows={rows}
              rowKey={(r) => r.id}
              onRowClick={(r) => navigate(`/dashboard/sessions/${r.id}`)}
              empty={<EmptyState icon="doc" title="No sessions yet" body="Verifications appear here as soon as they start." />}
            />
          )}
        </>
      )}
    </DashboardShell>
  );
}

/** The review queue is the same list, pinned to what a human still has to decide. */
export function ReviewQueue() {
  return <SessionsList initialFilter="review" title="Review queue" />;
}
