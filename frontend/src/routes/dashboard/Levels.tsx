import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, type Level } from "../../lib/api";
import s from "./Levels.module.css";

const DOC_LABEL: Record<string, string> = {
  bd_nid_smart: "NID (smart)",
  bd_nid_old: "NID (laminated)",
  passport: "Passport",
  bd_dl: "Driving licence",
};

const columns: Column<Level>[] = [
  {
    key: "name",
    header: "Level",
    render: (l) => (
      <span className={s.nameCell}>
        <span className="t-body-strong">{l.name}</span>
        <span className={`t-caption ${s.id}`}>{l.id}</span>
      </span>
    ),
  },
  {
    key: "documents",
    header: "Documents",
    render: (l) => (
      <span className={s.tags}>
        {l.documents.length
          ? l.documents.map((d) => (
              <span key={d} className={s.tag}>
                {DOC_LABEL[d] ?? d}
              </span>
            ))
          : "—"}
      </span>
    ),
  },
  {
    key: "steps",
    header: "Steps",
    render: (l) => (
      <span className={s.tags}>
        {l.steps.map((step) => (
          <span key={step} className={s.tag}>
            {step}
          </span>
        ))}
      </span>
    ),
  },
  {
    key: "thresholds",
    header: "Thresholds",
    render: (l) => {
      const entries = Object.entries(l.thresholds ?? {});
      if (!entries.length) return <span className="t-caption">Defaults</span>;
      return (
        <span className={s.thresholds}>
          {entries.map(([k, v]) => (
            <span key={k} className="t-caption">
              {k.replaceAll("_", " ")} <strong>{v}</strong>
            </span>
          ))}
        </span>
      );
    },
  },
  {
    key: "auto",
    header: "Auto-approve",
    align: "right",
    render: (l) => <span className="t-body">{l.auto_approve ? "Yes" : "Review everything"}</span>,
  },
];

/** Levels, read-only. Editing them is an API operation (POST/PATCH /v1/levels
    with a key) so that a change to decision thresholds always leaves a
    server-side audit trail. */
export function Levels() {
  const [rows, setRows] = useState<Level[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setRows(null);
    try {
      setRows(await api.levels());
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load levels.");
      setRows([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <DashboardShell
      title="Levels"
      actions={
        <Button variant="secondary" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      <p className={`t-body ${s.lede}`}>
        A level decides which documents a verification accepts, which steps it runs, and how strict
        the decision is. Create or change them with <code className="t-mono">/v1/levels</code> using
        an API key.
      </p>

      {error ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load levels"
          body={error}
          action={<Button onClick={() => void load()}>Try again</Button>}
        />
      ) : rows === null ? (
        <SkeletonTable rows={3} />
      ) : (
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(l) => l.id}
          empty={
            <EmptyState
              icon="info"
              title="No levels yet"
              body="Create one with POST /v1/levels to start verifying."
            />
          }
        />
      )}
    </DashboardShell>
  );
}
