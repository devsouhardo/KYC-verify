import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import { formatPercent } from "../../lib/format";
import { journey } from "../../lib/journey";
import s from "./ConfirmFields.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

/** Human labels for the fields the extraction ladder returns. An unmapped key
    is shown de-slugged rather than hidden — the applicant should see every
    value that was read off their document. */
const LABELS: Record<string, string> = {
  full_name: "Full name",
  name_bn: "নাম",
  date_of_birth: "Date of birth",
  id_number: "ID number",
  expires: "Expires",
  nationality: "Nationality",
  sex: "Sex",
  place_of_birth: "Place of birth",
};

function labelFor(key: string): string {
  return LABELS[key] ?? key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

const LOW_CONFIDENCE = 0.9;

/** Check-your-details (UX flow S5). Everything read off the ID is editable;
    only the fields the applicant actually changed are sent, and the server
    marks those as edited so the decision can weigh them accordingly. */
export function ConfirmFields() {
  const navigate = useNavigate();
  const fields = journey.fields;
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(fields ?? {}).map(([k, f]) => [k, f.value ?? ""])),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  // Nothing to confirm means the flow was entered sideways (refresh, deep link):
  // let the bootstrap decide where this session actually belongs.
  useEffect(() => {
    if (!fields) navigate("/", { replace: true });
  }, [fields, navigate]);
  if (!fields) return null;

  async function confirm() {
    if (!fields) return;
    setBusy(true);
    setError(false);
    const edits = Object.fromEntries(
      Object.entries(values).filter(([k, v]) => v !== (fields[k]?.value ?? "")),
    );
    try {
      await api.confirm(edits);
      navigate("/selfie");
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  return (
    <JourneyShell
      steps={STEPS}
      current={0}
      footer={
        <Button block loading={busy} onClick={() => void confirm()}>
          Confirm
        </Button>
      }
    >
      <div className="stack-lg">
        <div className="stack-sm">
          <h1 className="t-h1">Check your details</h1>
          <p className="t-body-lg">Make sure these match your ID exactly. Fix anything we got wrong.</p>
        </div>

        <Card className="stack-sm">
          <div className={s.cardHead}>
            <span className="icon-chip icon-chip--sm">
              <Icon name="id" size={20} />
            </span>
            <p className={`t-body-strong ${s.cardHeadTitle}`}>What we read from your ID</p>
          </div>

          {journey.portrait ? (
            <div className={s.portraitRow}>
              <img className={s.portrait} src={journey.portrait} alt="The photo on your ID" />
              <p className={`t-small ${s.portraitNote}`}>
                The photo on your ID. If this isn&apos;t you, your verification will not pass.
              </p>
            </div>
          ) : null}

          <div className={s.fields}>
            {Object.entries(fields).map(([key, f]) => {
              const edited = values[key] !== (f.value ?? "");
              return (
                <div key={key} className={s.field}>
                  {/* The label row carries the confidence badge, so the reader's
                      certainty sits right next to the value it applies to. */}
                  <label className={s.fieldHead} htmlFor={`f-${key}`}>
                    <span className={`t-caption ${s.fieldLabel}`}>{labelFor(key)}</span>
                    <span
                      className={`${s.confPill} ${
                        edited ? s.confEdited : f.confidence < LOW_CONFIDENCE ? s.confLow : s.confOk
                      }`}
                    >
                      {edited ? (
                        "Edited"
                      ) : (
                        <>
                          <span className="u-visually-hidden">Confidence </span>
                          {formatPercent(f.confidence)}
                        </>
                      )}
                    </span>
                  </label>
                  <input
                    id={`f-${key}`}
                    className="field__input"
                    value={values[key]}
                    onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
                  />
                </div>
              );
            })}
          </div>
        </Card>

        <p className={`t-small ${s.hint}`}>
          <Icon name="info" size={16} aria-hidden="true" />
          <span>Corrections are recorded and may be checked by a person.</span>
        </p>

        {error ? (
          <p className={`t-small ${s.hint}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            <span>We couldn&apos;t save your details. Check your connection and try again.</span>
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
