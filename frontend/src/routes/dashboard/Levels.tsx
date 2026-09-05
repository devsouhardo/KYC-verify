import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "../../components/Button";
import { DashboardShell } from "../../components/DashboardShell";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { Modal } from "../../components/Modal";
import { SkeletonTable } from "../../components/dashboard";
import { api, isApiError, type DocumentOption, type Level, type LevelPatch, type LevelRevision } from "../../lib/api";
import { documentLabel, levelDocumentOptions } from "../../lib/documents";
import s from "./Levels.module.css";

// Honest scope (DEVIATIONS.md): a level is exactly these four things — which
// steps run, which documents are accepted, how strict each threshold is, and
// whether a pass auto-approves. Not an arbitrary DAG, so the builder has no
// canvas: it is this fixed form.
const STEP_OPTIONS: [key: string, label: string][] = [
  ["document", "Document capture"],
  ["face", "Face match + liveness"],
  ["screening", "Watchlist screening"],
];

// A slider per threshold that already reads on a 0-1 scale (decisions.py
// DEFAULT_THRESHOLDS). old_doc_years/old_doc_match_delta/capture_* stay
// number-only from the existing per-session tweak panel (SessionDetail) —
// ponytail: fewer sliders to design copy for, add here if Siam wants them too.
const THRESHOLD_SLIDERS: [key: string, label: string, fallback: number][] = [
  ["match_min", "Face match — approve at or above", 0.45],
  ["liveness_min", "Liveness — approve at or above", 0.9],
  ["ocr_conf_min", "OCR confidence — approve at or above", 0.85],
  ["tamper_max", "Tamper score — decline at or above", 0.8],
  ["risk_review", "Risk score — send to review at or above", 0.5],
  ["risk_decline", "Risk score — decline at or above", 1],
  ["fast_pass_challenge_risk", "Fast pass — add a turn prompt at or above", 0.3],
];

interface Draft {
  name: string;
  documents: string[];
  steps: string[];
  thresholds: Record<string, number>;
  auto_approve: boolean;
}

function toDraft(level: Level): Draft {
  return {
    name: level.name,
    documents: [...level.documents],
    steps: [...level.steps],
    thresholds: { ...level.thresholds },
    auto_approve: level.auto_approve,
  };
}

/** Only the fields that actually changed — sent as-is to PATCH /d/levels/{id},
    which forwards the same object to PATCH /v1/levels/{id}'s own validation.
    A hand-written call with this payload produces a byte-identical result. */
function buildLevelPatch(original: Level, draft: Draft): LevelPatch {
  const patch: LevelPatch = {};
  if (draft.name !== original.name) patch.name = draft.name;
  if (JSON.stringify(draft.documents) !== JSON.stringify(original.documents)) patch.documents = draft.documents;
  if (JSON.stringify(draft.steps) !== JSON.stringify(original.steps)) patch.steps = draft.steps;
  if (JSON.stringify(draft.thresholds) !== JSON.stringify(original.thresholds)) patch.thresholds = draft.thresholds;
  if (draft.auto_approve !== original.auto_approve) patch.auto_approve = draft.auto_approve;
  return patch;
}

function toggled(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

const fmtWhen = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
};

const levelColumns = (catalogue: DocumentOption[]): Column<Level>[] => [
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
                {documentLabel(catalogue, d)}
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

/** Flow builder v1 (G10.6): a visual editor over level config — steps, doc
    types, threshold sliders, the auto-approve rule. Every save reuses the
    customer API's own PATCH /v1/levels/{id} validation server-side, so an
    invalid config surfaces the API's exact message and a save is
    byte-identical to a hand-written call with the same payload (tested in
    services/api/tests/test_level_builder.py). Every save is also versioned:
    the config as it stood just before is kept as a revision, restorable from
    the same panel. */
export function Levels() {
  const [rows, setRows] = useState<Level[] | null>(null);
  // The enabled registry (#251): what "documents accepted" offers. A failed
  // load leaves the editor with just the level's own ids, still saveable.
  const [catalogue, setCatalogue] = useState<DocumentOption[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [editing, setEditing] = useState<Level | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [revisions, setRevisions] = useState<LevelRevision[] | null>(null);
  const [revisionsError, setRevisionsError] = useState<string | null>(null);
  const [restoringId, setRestoringId] = useState<string | null>(null);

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
    api.documentCatalogue().then(setCatalogue, () => setCatalogue([]));
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const loadRevisions = useCallback(async (levelId: string) => {
    setRevisionsError(null);
    setRevisions(null);
    try {
      setRevisions(await api.levelRevisions(levelId));
    } catch (e) {
      setRevisionsError(isApiError(e) ? e.message : "Couldn't load revision history.");
      setRevisions([]);
    }
  }, []);

  function openEditor(level: Level) {
    setEditing(level);
    setDraft(toDraft(level));
    setSaveError(null);
    void loadRevisions(level.id);
  }

  function closeEditor() {
    setEditing(null);
    setDraft(null);
    setRevisions(null);
  }

  const patch = useMemo(() => (editing && draft ? buildLevelPatch(editing, draft) : {}), [editing, draft]);
  const dirty = Object.keys(patch).length > 0;

  async function save() {
    if (!editing || !dirty) return;
    setSaving(true);
    setSaveError(null);
    try {
      const updated = await api.patchLevel(editing.id, patch);
      setRows((prev) => prev?.map((l) => (l.id === updated.id ? updated : l)) ?? prev);
      setEditing(updated);
      setDraft(toDraft(updated));
      await loadRevisions(updated.id);
    } catch (e) {
      // The API's own validation message, verbatim — never reworded here.
      setSaveError(isApiError(e) ? e.message : "Couldn't save this level.");
    } finally {
      setSaving(false);
    }
  }

  async function restore(revision: LevelRevision) {
    if (!editing) return;
    setRestoringId(revision.id);
    setSaveError(null);
    try {
      const restored = await api.restoreLevelRevision(editing.id, revision.id);
      setRows((prev) => prev?.map((l) => (l.id === restored.id ? restored : l)) ?? prev);
      setEditing(restored);
      setDraft(toDraft(restored));
      await loadRevisions(restored.id);
    } catch (e) {
      setSaveError(isApiError(e) ? e.message : "Couldn't restore that revision.");
    } finally {
      setRestoringId(null);
    }
  }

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
        the decision is. Click a level to edit it — every change goes through the same validation as
        the API and is kept as a restorable revision.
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
          columns={levelColumns(catalogue)}
          rows={rows}
          rowKey={(l) => l.id}
          onRowClick={openEditor}
          empty={
            <EmptyState
              icon="info"
              title="No levels yet"
              body="Create one with POST /v1/levels to start verifying."
            />
          }
        />
      )}

      <Modal
        open={!!editing && !!draft}
        onClose={closeEditor}
        title={editing ? `Edit ${editing.name || editing.id}` : "Edit level"}
        footer={
          <div className={s.confirmActions}>
            <Button variant="tertiary" onClick={closeEditor}>
              Close
            </Button>
            <Button loading={saving} disabled={!dirty} onClick={() => void save()}>
              Save changes
            </Button>
          </div>
        }
      >
        {editing && draft ? (
          <div className={s.builder}>
            <label className="field">
              <span className="field__label">Name</span>
              <input
                className="field__input"
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </label>

            <fieldset className={s.group}>
              <legend className="field__label">Steps</legend>
              {STEP_OPTIONS.map(([key, label]) => (
                <label key={key} className={s.checkRow}>
                  <input
                    type="checkbox"
                    checked={draft.steps.includes(key)}
                    onChange={() => setDraft({ ...draft, steps: toggled(draft.steps, key) })}
                  />
                  <span className="t-body">{label}</span>
                </label>
              ))}
            </fieldset>

            <fieldset className={s.group}>
              <legend className="field__label">Documents accepted</legend>
              {levelDocumentOptions(catalogue, draft.documents).map(({ id, label }) => (
                <label key={id} className={s.checkRow}>
                  <input
                    type="checkbox"
                    checked={draft.documents.includes(id)}
                    onChange={() => setDraft({ ...draft, documents: toggled(draft.documents, id) })}
                  />
                  <span className="t-body">{label}</span>
                </label>
              ))}
            </fieldset>

            <fieldset className={s.group}>
              <legend className="field__label">Thresholds</legend>
              {THRESHOLD_SLIDERS.map(([key, label, fallback]) => {
                const value = draft.thresholds[key] ?? fallback;
                return (
                  <label key={key} className={s.sliderRow}>
                    <span className="t-body">{label}</span>
                    <span className={s.sliderControls}>
                      <input
                        type="range"
                        min={0}
                        max={1}
                        step={0.01}
                        value={value}
                        onChange={(e) =>
                          setDraft({ ...draft, thresholds: { ...draft.thresholds, [key]: Number(e.target.value) } })
                        }
                      />
                      <span className={`t-caption ${s.sliderValue}`}>{value.toFixed(2)}</span>
                    </span>
                  </label>
                );
              })}
            </fieldset>

            <fieldset className={s.group}>
              <legend className="field__label">Review rule</legend>
              <label className={s.checkRow}>
                <input
                  type="checkbox"
                  checked={draft.auto_approve}
                  onChange={(e) => setDraft({ ...draft, auto_approve: e.target.checked })}
                />
                <span className="t-body">Auto-approve clean passes (uncheck to send every pass to review)</span>
              </label>
            </fieldset>

            {saveError ? (
              <p className={`t-small ${s.error}`} role="alert">
                <Icon name="alert" size={16} aria-hidden="true" /> <span>{saveError}</span>
              </p>
            ) : null}

            <div className={s.revisions}>
              <h3 className={`t-body-strong ${s.revisionsTitle}`}>Revision history</h3>
              {revisionsError ? (
                <p className={`t-small ${s.error}`} role="alert">
                  {revisionsError}
                </p>
              ) : revisions === null ? (
                <p className="t-caption">Loading…</p>
              ) : revisions.length === 0 ? (
                <p className="t-caption">No changes yet — this is the level as created.</p>
              ) : (
                <ul className={s.revisionList}>
                  {revisions.map((r) => (
                    <li key={r.id} className={s.revisionRow}>
                      <span className="t-caption">{fmtWhen(r.created_at)}</span>
                      <span className="t-caption">{r.snapshot.name ?? editing.name}</span>
                      <Button
                        variant="tertiary"
                        loading={restoringId === r.id}
                        onClick={() => void restore(r)}
                      >
                        <Icon name="retake" size={14} aria-hidden="true" /> Restore
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : null}
      </Modal>
    </DashboardShell>
  );
}
