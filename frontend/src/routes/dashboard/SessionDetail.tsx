import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { StatusPill } from "../../components/StatusPill";
import { Bento, Cell, SkeletonTable, StatTile } from "../../components/dashboard";
import { api, isApiError, type Assignee, type Screening, type SessionDetail as Detail } from "../../lib/api";
import { assignOptions } from "../../lib/assignment";
import { formatAge, formatDateTime, formatPercent, statusLabel, statusToPill } from "../../lib/format";
import { screeningState } from "../../lib/screening";
import s from "./SessionDetail.module.css";

const LOW_CONFIDENCE = 0.9;

/** Evidence keys the API can return. Portrait + selfie are the pair the face
    match compared; the rectified sides are what extraction read. */
const EVIDENCE_LABELS: Record<string, string> = {
  doc_front: "Document — front (rectified)",
  doc_back: "Document — back (rectified)",
  portrait: "Portrait from ID (compared)",
  selfie: "Selfie (compared)",
  doc_front_raw: "Front — as captured",
  doc_back_raw: "Back — as captured",
};

type TamperRegion = NonNullable<NonNullable<Detail["tamper"]>["regions"]>[number];

const FLAG_CLASS = { hit: s.flagHit, clear: s.flagClear, gap: s.flagGap } as const;

/** Watchlist screening (G5.3) for the person resolving the review.

    The compliance doc promises a hit is "a person's judgement call, made with
    the matched name, the list it came from and the score in front of them" —
    so all three are here, one row per match, strongest first. The list block
    below them is the provenance of the search itself: "no matches" means
    nothing without what was searched and how fresh it was.

    Renders nothing at all when the level never asked for a screening, which
    is most sessions. */
function ScreeningCard({ screening }: { screening: Screening }) {
  const state = screeningState(screening);
  if (!state) return null;

  const hits = [...screening.hits].sort((a, b) => b.score - a.score);

  // Each list carries its own load time. The oldest is the one that matters:
  // it is the freshness the whole search is only as good as.
  const oldest = screening.lists.reduce<string | null>(
    (worst, l) => (l.loaded_at && (!worst || l.loaded_at < worst) ? l.loaded_at : worst),
    null,
  );

  return (
    <Card className={s.screening}>
      <div className={s.panelHead}>
        <p className="t-body-strong">Watchlist screening</p>
        <span className={`${s.flag} ${FLAG_CLASS[state.kind]}`}>
          <span className={s.flagDot} aria-hidden="true" />
          {state.label}
        </span>
      </div>

      {hits.length ? (
        <ul className={s.hits}>
          {hits.map((hit) => (
            <li key={`${hit.list}:${hit.entry_id}`} className={s.hit}>
              <div>
                <div className={s.hitName}>{hit.name}</div>
                <div className={s.hitMeta}>
                  {[hit.list, hit.entry_id, hit.dob ? `born ${hit.dob}` : null].filter(Boolean).join(" · ")}
                </div>
                {hit.programs?.length ? <div className={s.hitMeta}>{hit.programs.join(", ")}</div> : null}
              </div>
              <div className={s.hitScore}>
                <span className={s.hitScoreNum}>{hit.score.toFixed(2)}</span>
                <span className={s.hitScoreLabel}>match</span>
                <span className={s.bar} aria-hidden="true">
                  <span style={{ width: `${Math.round(Math.min(1, Math.max(0, hit.score)) * 100)}%` }} />
                </span>
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      {screening.checked ? (
        <p className={s.provenance}>
          Searched {screening.lists.map((l) => `${l.list} ${l.version}`).join(", ") || "nothing"}
          {oldest ? ` — oldest copy loaded ${formatDateTime(oldest)}` : ""}
        </p>
      ) : (
        <p className="t-small">
          This level requires a screening and none ran.{" "}
          {screening.provider
            ? "Nothing was loaded to search at the time, so no list was consulted."
            : "No name reached the screening step — extraction did not complete, or the provider was unreachable."}
        </p>
      )}
    </Card>
  );
}

function TamperEvidenceImage({ url, label, regions }: { url: string; label: string; regions: TamperRegion[] }) {
  const frameRef = useRef<HTMLSpanElement>(null);
  const [naturalSize, setNaturalSize] = useState<[number, number] | null>(null);
  const [frameSize, setFrameSize] = useState<[number, number] | null>(null);

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame || !naturalSize) return;
    const measure = () => setFrameSize([frame.clientWidth, frame.clientHeight]);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(frame);
    return () => observer.disconnect();
  }, [naturalSize]);

  const regionStyle = (region: TamperRegion): CSSProperties | null => {
    if (!region.bbox || !naturalSize || !frameSize || !frameSize[0] || !frameSize[1]) return null;
    const [naturalWidth, naturalHeight] = naturalSize;
    const [frameWidth, frameHeight] = frameSize;
    const [x, y, width, height] = region.bbox;
    const x1 = Math.max(0, Math.min(naturalWidth, x));
    const y1 = Math.max(0, Math.min(naturalHeight, y));
    const x2 = Math.max(x1, Math.min(naturalWidth, x + width));
    const y2 = Math.max(y1, Math.min(naturalHeight, y + height));
    const scale = Math.min(frameWidth / naturalWidth, frameHeight / naturalHeight);
    const offsetX = (frameWidth - naturalWidth * scale) / 2;
    const offsetY = (frameHeight - naturalHeight * scale) / 2;
    return {
      position: "absolute",
      left: `${((offsetX + x1 * scale) / frameWidth) * 100}%`,
      top: `${((offsetY + y1 * scale) / frameHeight) * 100}%`,
      width: `${(((x2 - x1) * scale) / frameWidth) * 100}%`,
      height: `${(((y2 - y1) * scale) / frameHeight) * 100}%`,
      border: "2px solid var(--negative)",
      background: "rgba(208, 50, 56, 0.16)",
      boxShadow: "0 0 0 1px rgba(255, 255, 255, 0.8)",
      pointerEvents: "none",
      zIndex: 1,
    };
  };

  return (
    <a className={s.thumb} href={url} target="_blank" rel="noopener noreferrer">
      <span
        ref={frameRef}
        style={{ position: "relative", width: "100%", height: "100%", minHeight: 0, overflow: "hidden" }}
      >
        <img
          src={url}
          alt={label}
          style={{ objectFit: "contain" }}
          onLoad={(event) => setNaturalSize([event.currentTarget.naturalWidth, event.currentTarget.naturalHeight])}
        />
        {regions.map((region, index) => {
          const style = regionStyle(region);
          return style ? (
            <div
              key={`${region.kind ?? "tamper"}-${index}`}
              role="img"
              aria-label={`Suspected ${region.kind?.replaceAll("_", " ") ?? "tamper"} region${region.score === undefined ? "" : `, score ${formatPercent(region.score)}`}`}
              data-tamper-region
              style={style}
            />
          ) : null;
        })}
      </span>
      <span className="t-caption">{label}</span>
    </a>
  );
}

function scoreClass(score: number, floor: number): string {
  if (score >= floor) return s.scoreOk;
  return score >= floor - 0.15 ? s.scoreWarn : s.scoreBad;
}

/** Thresholds the dashboard lets an admin tweak, with display labels. */
const TWEAKABLE: [key: string, label: string][] = [
  ["match_min", "Face match min"],
  ["liveness_min", "Liveness min"],
  ["ocr_conf_min", "OCR confidence min"],
  ["old_doc_years", "Old-doc years"],
  ["old_doc_match_delta", "Old-doc match delta"],
];

/** pass (≥ min) / borderline (≥ floor, goes to review) / fail (below floor). */
function gateClass(value: number, min: number, floor: number): string {
  return value >= min ? s.scoreOk : value >= floor ? s.scoreWarn : s.scoreBad;
}

const fmtTime = (at?: number) =>
  at ? new Date(at * 1000).toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" }) : "";

/** Diagnosis: the compared photo pair, raw signals vs the thresholds the
    decision engine applied, a threshold editor, the event log, and raw JSON.
    Built for "is the face match actually working?" — not for applicants. */
function DiagnosisCard({
  detail,
  busy,
  tweaks,
  setTweaks,
  tweakMsg,
  onSave,
}: {
  detail: Detail;
  busy: boolean;
  tweaks: Record<string, string>;
  setTweaks: (fn: (t: Record<string, string>) => Record<string, string>) => void;
  tweakMsg: string | null;
  onSave: () => void;
}) {
  const diag = detail.diagnosis;
  if (!diag) return null;
  const t = diag.thresholds;
  const face = detail.face;
  const oldDoc = diag.portrait_age_years !== null && diag.portrait_age_years >= (t.old_doc_years ?? 7);
  const matchMin = (t.match_min ?? 0) - (oldDoc ? (t.old_doc_match_delta ?? 0) : 0);

  const pair: [caption: string, url: string][] = (
    [
      ["ID portrait", detail.evidence.portrait],
      ["Selfie", detail.evidence.selfie],
    ] as [string, string | undefined][]
  ).filter((e): e is [string, string] => !!e[1] && /^https?:/.test(e[1]));

  // Notes get their own card below (Case management) — this timeline is the
  // decision-relevant event stream, not the whole session_events firehose.
  const log = (detail.events ?? []).filter((e) => e.type !== "evidence_url_issued" && e.type !== "note");
  const evidenceViews = (detail.events ?? []).length - log.length;

  const jsonBlocks: [label: string, obj: unknown][] = [
    ["Extraction", detail.extraction],
    ["Face + decision", { face: detail.face, decision: detail.decision, challenge: diag.face_challenge, checks: diag.checks }],
  ];

  return (
    <Card className={s.decision}>
      <p className="t-body-strong">Diagnosis</p>
      <p className={`t-caption ${s.dim}`}>
        Raw scores against the thresholds the decision engine applied. Cosine scale, not percent.
      </p>

      {pair.length === 2 ? (
        <div className={s.compare}>
          {pair.map(([caption, url]) => (
            <figure key={caption} className={s.compareFig}>
              <span className={`${s.thumb} ${s.compareThumb}`}>
                <img className={s.faceBackdrop} src={url} alt="" aria-hidden="true" />
                <img className={s.faceContain} src={url} alt={caption} />
              </span>
              <figcaption className="t-caption">{caption}</figcaption>
            </figure>
          ))}
        </div>
      ) : (
        <p className={`t-small ${s.dim}`}>
          Compared photos unavailable — the portrait/selfie pair appears once the face step ran (cloud evidence only).
        </p>
      )}

      <dl className={s.kvList}>
        {face ? (
          <>
            <div className={s.kv}>
              <dt>Face match (cosine)</dt>
              <dd className={gateClass(face.match, matchMin, diag.floors.match)}>
                {face.match.toFixed(2)} · approve ≥ {matchMin.toFixed(2)} · decline &lt; {diag.floors.match.toFixed(2)}
              </dd>
            </div>
            <div className={s.kv}>
              <dt>Liveness ({face.liveness_mode})</dt>
              <dd className={gateClass(face.liveness, t.liveness_min ?? 0.9, diag.floors.liveness)}>
                {face.liveness.toFixed(2)} · approve ≥ {(t.liveness_min ?? 0.9).toFixed(2)} · decline &lt; {diag.floors.liveness.toFixed(2)}
              </dd>
            </div>
            {face.pad_score !== undefined && face.pad_score !== face.liveness ? (
              <div className={s.kv}>
                <dt>Raw PAD (pre-floor)</dt>
                <dd>{face.pad_score.toFixed(2)} · liveness shows 0.95 because the head turn verified</dd>
              </div>
            ) : null}
            {face.pad ? (
              <div className={s.kv}>
                <dt>PAD engine</dt>
                <dd className={face.pad === "detector_confidence" ? s.scoreWarn : undefined}>
                  {face.pad}
                  {face.pad === "detector_confidence" ? " — model missing, weak signal" : ""}
                </dd>
              </div>
            ) : null}
            {face.portrait_px != null ? (
              <div className={s.kv}>
                <dt>Doc portrait size</dt>
                <dd className={face.portrait_px < 112 ? s.scoreWarn : undefined}>
                  {face.portrait_px}px{face.portrait_px < 112 ? " — weak match evidence, review-only" : ""}
                </dd>
              </div>
            ) : null}
            {face.returning_match !== undefined ? (
              <div className={s.kv}>
                <dt>Returning applicant</dt>
                <dd className={s.scoreOk}>selfie matches prior approval · {face.returning_match.toFixed(2)}</dd>
              </div>
            ) : null}
          </>
        ) : (
          <div className={s.kv}>
            <dt>Face match</dt>
            <dd className={s.dim}>not run yet</dd>
          </div>
        )}
        {diag.ocr_mean_confidence !== null ? (
          <div className={s.kv}>
            <dt>OCR mean confidence</dt>
            <dd className={gateClass(diag.ocr_mean_confidence, t.ocr_conf_min ?? 0.85, 0)}>
              {diag.ocr_mean_confidence.toFixed(2)} · review &lt; {(t.ocr_conf_min ?? 0.85).toFixed(2)}
            </dd>
          </div>
        ) : null}
        <div className={s.kv}>
          <dt>Portrait age</dt>
          <dd>
            {diag.portrait_age_years !== null ? `${diag.portrait_age_years.toFixed(1)} y` : "unknown"}
            {oldDoc ? ` · old doc, match min relaxed by ${(t.old_doc_match_delta ?? 0).toFixed(2)}` : ""}
          </dd>
        </div>
        {diag.extraction_path ? (
          <div className={s.kv}>
            <dt>Extraction tier</dt>
            <dd>{diag.extraction_path}</dd>
          </div>
        ) : null}
        {Object.entries(diag.checks).map(([k, v]) => (
          <div key={k} className={s.kv}>
            <dt>Check: {k.replaceAll("_", " ")}</dt>
            <dd className={v === "fail" ? s.scoreBad : s.scoreOk}>{v}</dd>
          </div>
        ))}
        {Object.keys(diag.attempts).length ? (
          <div className={s.kv}>
            <dt>Attempts</dt>
            <dd>
              {Object.entries(diag.attempts)
                .map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`)
                .join(" · ")}
            </dd>
          </div>
        ) : null}
      </dl>

      <div className={s.diagEdit}>
        {TWEAKABLE.map(([key, label]) => (
          <label key={key} className="field">
            <span className="field__label">{label}</span>
            <input
              className="field__input"
              type="number"
              step="0.01"
              value={tweaks[key] ?? String(t[key] ?? "")}
              onChange={(e) => setTweaks((prev) => ({ ...prev, [key]: e.target.value }))}
            />
          </label>
        ))}
      </div>
      <div className={s.matchRow}>
        <Button variant="secondary" loading={busy} onClick={onSave}>
          Save thresholds for {detail.level}
        </Button>
        {tweakMsg ? <span className={`t-small ${s.dim}`}>{tweakMsg}</span> : null}
      </div>

      {log.length ? (
        <ol className={s.timeline}>
          {log.map((e, i) => (
            <li key={i} className={s.event}>
              <span className={s.dot} aria-hidden="true" />
              <span className="t-body-strong">
                {e.type === "status" && typeof e.to === "string" ? `→ ${e.to.replaceAll("_", " ")}` : e.type.replaceAll("_", " ")}
              </span>
              {e.prompt ? (
                <span className="t-small">
                  {e.prompt.replaceAll("_", " ")}
                  {e.issue ? ` · ${e.issue.replaceAll("_", " ")} (saw ${e.observed ?? "?"})` : ""}
                </span>
              ) : null}
              <span className={`t-caption ${s.eventTime}`}>{fmtTime(e.at)}</span>
            </li>
          ))}
        </ol>
      ) : null}
      {evidenceViews ? <p className={`t-caption ${s.dim}`}>{evidenceViews} evidence views logged (hidden above).</p> : null}

      <div className={s.jsonViewers}>
        {jsonBlocks.map(([label, obj]) => (
          <details key={label} className={s.jsonDetails}>
            <summary className={s.jsonSummary}>
              <span className={s.jsonChevron} aria-hidden="true" />
              <span className="t-body-strong">{label}</span>
            </summary>
            <pre className={s.jsonPre}>{JSON.stringify(obj, null, 2)}</pre>
          </details>
        ))}
      </div>
    </Card>
  );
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
  // Diagnosis threshold editor: draft values keyed by threshold name; only
  // fields the operator actually changed are sent.
  const [tweaks, setTweaks] = useState<Record<string, string>>({});
  const [tweakMsg, setTweakMsg] = useState<string | null>(null);
  // Case management (G10.7): assignment + note thread. The picker is built
  // from /d/team/assignable (G10.8); a roster that fails to load leaves the
  // select with just "Unassigned" and whatever is currently assigned.
  const [roster, setRoster] = useState<Assignee[]>([]);
  const [assignBusy, setAssignBusy] = useState(false);
  const [noteText, setNoteText] = useState("");
  const [noteBusy, setNoteBusy] = useState(false);
  const [noteError, setNoteError] = useState<string | null>(null);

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

  useEffect(() => {
    api.assignableTeam().then(setRoster, () => setRoster([]));
  }, []);

  async function assign(uid: string) {
    setAssignBusy(true);
    setError(null);
    try {
      await api.assignSession(id, uid || null);
      await load();
    } catch (e) {
      setError(isApiError(e) ? e.message : "Couldn't update the assignment.");
    } finally {
      setAssignBusy(false);
    }
  }

  async function addNote() {
    const text = noteText.trim();
    if (!text) return;
    setNoteBusy(true);
    setNoteError(null);
    try {
      await api.addSessionNote(id, text);
      setNoteText("");
      await load();
    } catch (e) {
      setNoteError(isApiError(e) ? e.message : "Couldn't add that note.");
    } finally {
      setNoteBusy(false);
    }
  }

  async function saveThresholds() {
    const current = detail?.diagnosis?.thresholds ?? {};
    const changed: Record<string, number> = {};
    for (const [k, v] of Object.entries(tweaks)) {
      const n = Number(v);
      if (v !== "" && Number.isFinite(n) && n !== current[k]) changed[k] = n;
    }
    if (!detail || !Object.keys(changed).length) return;
    setBusy(true);
    setTweakMsg(null);
    try {
      await api.updateThresholds(detail.level, changed);
      setTweaks({});
      setTweakMsg("Saved. Applies to future decisions on this level.");
      await load();
    } catch (e) {
      setTweakMsg(isApiError(e) ? e.message : "Couldn't save thresholds.");
    } finally {
      setBusy(false);
    }
  }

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
        {detail.review ? (
          <span className={detail.review.breach ? "pill pill--rejected" : "pill pill--processing"}>
            <span className="pill__glyph" aria-hidden="true">
              ⏱
            </span>
            <span>
              {formatAge(detail.review.age_hours)} in review{detail.review.breach ? " — SLA breached" : ""}
            </span>
          </span>
        ) : null}
      </div>

      {detail.status === "review" || detail.assigned_to ? (
        <Card className={s.decision}>
          <p className="t-body-strong">Case management</p>
          <div className={s.matchRow}>
            <label className="field" style={{ flex: 1 }}>
              <span className="field__label">Assigned to</span>
              <select
                className="field__input"
                value={detail.assigned_to ?? ""}
                onChange={(e) => void assign(e.target.value)}
                disabled={assignBusy}
              >
                {assignOptions(roster, detail.assigned_to).map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <p className="t-body-strong">Notes</p>
          {(detail.events ?? []).filter((e) => e.type === "note").length ? (
            <ul className={s.noteList}>
              {(detail.events ?? [])
                .filter((e) => e.type === "note")
                .map((n, i) => (
                  <li key={i} className={s.note}>
                    <span className={`t-caption ${s.dim}`}>
                      {n.by} · {fmtTime(n.at)}
                    </span>
                    <p className="t-body">{n.text}</p>
                  </li>
                ))}
            </ul>
          ) : (
            <p className={`t-small ${s.dim}`}>No notes yet.</p>
          )}
          <div className={s.matchRow}>
            <input
              className="field__input"
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
              placeholder="Add a note for the team…"
            />
            <Button variant="secondary" loading={noteBusy} disabled={!noteText.trim()} onClick={() => void addNote()}>
              Add note
            </Button>
          </div>
          {noteError ? (
            <p className={`t-small ${s.dim}`} role="alert">
              <Icon name="alert" size={14} /> {noteError}
            </p>
          ) : null}
        </Card>
      ) : null}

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

      {detail.screening ? <ScreeningCard screening={detail.screening} /> : null}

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
              const tamperRegions = detail.tamper?.regions ?? [];
              if (key === "doc_front_raw" && tamperRegions.length) {
                return <TamperEvidenceImage key={key} url={url} label={label} regions={tamperRegions} />;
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

      {detail.diagnosis ? <DiagnosisCard detail={detail} busy={busy} tweaks={tweaks} setTweaks={setTweaks} tweakMsg={tweakMsg} onSave={() => void saveThresholds()} /> : null}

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
