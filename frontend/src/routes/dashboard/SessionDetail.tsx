import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { StatusPill } from "../../components/StatusPill";
import { Bento, Cell, SkeletonTable, StatTile } from "../../components/dashboard";
import { api, isApiError, type SessionDetail as Detail } from "../../lib/api";
import { formatDateTime, formatPercent, statusLabel, statusToPill } from "../../lib/format";
import s from "./SessionDetail.module.css";

const LOW_CONFIDENCE = 0.9;

/** Evidence keys the API can return, in the order a reviewer wants them. */
const EVIDENCE_LABELS: Record<string, string> = {
  doc_front: "Document — front",
  doc_back: "Document — back",
  doc_front_raw: "Document — as captured",
  selfie: "Selfie",
};

function scoreClass(score: number, floor: number): string {
  if (score >= floor) return s.scoreOk;
  return score >= floor - 0.15 ? s.scoreWarn : s.scoreBad;
}

/** One session, everything a reviewer needs to decide: what was read, how the
    face scored, why the system landed where it did, and the evidence itself.
    Evidence URLs are signed and audited server-side — every issue is logged. */
export function SessionDetail() {
  const { id = "" } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      setDetail(await api.getSession(id));
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't load this session.");
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(outcome: "approved" | "declined") {
    setBusy(true);
    try {
      await api.decide(id, outcome, note);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "That decision didn't go through.");
    } finally {
      setBusy(false);
    }
  }

  if (error && !detail) {
    return (
      <DashboardShell title="Session" back={{ label: "Sessions", to: "/dashboard/sessions" }}>
        <EmptyState
          icon="linkOff"
          title="Couldn't load this session"
          body={error}
          action={<Button onClick={() => navigate("/dashboard/sessions")}>Back to sessions</Button>}
        />
      </DashboardShell>
    );
  }

  if (!detail) {
    return (
      <DashboardShell title="Session" back={{ label: "Sessions", to: "/dashboard/sessions" }}>
        <SkeletonTable />
      </DashboardShell>
    );
  }

  const fields = Object.entries(detail.extraction?.fields ?? {});
  const evidence = Object.entries(detail.evidence ?? {});
  // An in-flight session has nothing to review yet. Say that, rather than
  // rendering a page of empty cards.
  const empty = !fields.length && !evidence.length && !detail.face && !detail.decision;

  return (
    <DashboardShell
      title={detail.reference || "Session"}
      back={{ label: "Sessions", to: "/dashboard/sessions" }}
      actions={<StatusPill status={statusToPill(detail.status)} label={statusLabel(detail.status)} />}
    >
      <div className={s.meta}>
        <span className={`t-mono ${s.id}`}>{detail.id}</span>
        <span className={s.metaChip}>{detail.level}</span>
        {detail.created_at ? <span className={s.metaChip}>{formatDateTime(detail.created_at)}</span> : null}
        {detail.erased ? <span className={s.metaChip}>PII erased</span> : null}
      </div>

      {empty ? (
        <EmptyState
          icon="clock"
          title="Still in progress"
          body={`This session is ${statusLabel(detail.status).toLowerCase()} — there's nothing to review until the applicant finishes.`}
        />
      ) : null}

      <Bento>
        {detail.face ? (
          <>
            <Cell span={4}>
              <StatTile
                label="Face match"
                value={<span className={scoreClass(detail.face.match, 0.8)}>{formatPercent(detail.face.match)}</span>}
              />
            </Cell>
            <Cell span={4}>
              <StatTile
                label="Liveness"
                value={<span className={scoreClass(detail.face.liveness, 0.9)}>{formatPercent(detail.face.liveness)}</span>}
                foot={detail.face.liveness_mode}
              />
            </Cell>
          </>
        ) : null}
        {detail.decision ? (
          <Cell span={4}>
            <StatTile
              label="Decision"
              value={statusLabel(detail.status)}
              foot={`by ${detail.decision.decided_by}${detail.decision.decided_at ? ` · ${formatDateTime(detail.decision.decided_at)}` : ""}`}
            />
          </Cell>
        ) : null}
      </Bento>

      {detail.decision?.reasons?.length ? (
        <Card className={s.decision}>
          <p className="t-body-strong">Why</p>
          <ul className={s.reasons}>
            {detail.decision.reasons.map((r) => (
              <li key={r} className={s.reason}>
                <span className={s.reasonDot} aria-hidden="true" />
                <span className="t-small">{r.replaceAll("_", " ")}</span>
              </li>
            ))}
          </ul>
          {detail.decision.reviewer_note ? (
            <p className={`t-small ${s.dim}`}>Reviewer note: {detail.decision.reviewer_note}</p>
          ) : null}
        </Card>
      ) : null}

      {fields.length ? (
        <Card className={s.fields}>
          <p className="t-body-strong">Read from the document</p>
          {fields.map(([key, f]) => (
            <div key={key} className={s.field}>
              <div className={s.fieldTop}>
                <span className="t-caption">{key.replaceAll("_", " ")}</span>
                <span className={`${s.conf} ${f.confidence < LOW_CONFIDENCE ? s.confLow : s.confOk}`}>
                  {f.edited ? "edited by applicant" : formatPercent(f.confidence)}
                </span>
              </div>
              <p className="t-body-strong">{f.value || "—"}</p>
              <span className={s.bar} aria-hidden="true">
                <span
                  className={`${s.barFill} ${f.confidence < LOW_CONFIDENCE ? s.barFillLow : ""}`}
                  style={{ width: `${Math.round(f.confidence * 100)}%` }}
                />
              </span>
            </div>
          ))}
        </Card>
      ) : null}

      {evidence.length ? (
        <Card className={s.evidenceGroup}>
          <p className="t-body-strong">Evidence</p>
          <p className={`t-caption ${s.dim}`}>Links are signed, time-limited, and every issue is recorded.</p>
          <div className={s.docGrid}>
            {evidence.map(([key, url]) => {
              const label = EVIDENCE_LABELS[key] ?? key;
              // Local mode hands back an in-memory object reference rather than
              // a signed HTTPS URL — show it as a label, not a broken image.
              if (!/^https?:/.test(url)) {
                return (
                  <span key={key} className={s.thumb}>
                    <Icon name="doc" size={24} />
                    <span className="t-caption">{label}</span>
                  </span>
                );
              }
              return (
                <a key={key} className={s.thumb} href={url} target="_blank" rel="noopener noreferrer">
                  <img src={url} alt={label} />
                  <span className="t-caption">{label}</span>
                </a>
              );
            })}
          </div>
        </Card>
      ) : null}

      {detail.status === "review" ? (
        <Card className={s.decision}>
          <p className="t-body-strong">Resolve this review</p>
          <label className="field">
            <span className="field__label">Reviewer note</span>
            <input
              className="field__input"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="What did you check?"
            />
          </label>
          <div className={s.matchRow}>
            <Button loading={busy} onClick={() => void decide("approved")}>
              Approve
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => void decide("declined")}>
              Decline
            </Button>
          </div>
          {error ? (
            <p className={`t-small ${s.dim}`} role="alert">
              <Icon name="alert" size={14} /> {error}
            </p>
          ) : null}
        </Card>
      ) : null}
    </DashboardShell>
  );
}
