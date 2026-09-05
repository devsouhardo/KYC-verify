import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell, useJourneySteps } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import { fieldLabel, formatPercent } from "../../lib/format";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./ConfirmFields.module.css";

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
  const t = useT();
  const STEPS = useJourneySteps();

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
          {t("confirm.confirm")}
        </Button>
      }
    >
      <div className="stack-lg">
        <div className="stack-sm">
          <h1 className="t-h1">{t("confirm.title")}</h1>
          <p className="t-body-lg">{t("confirm.lede")}</p>
        </div>

        <Card className="stack-sm">
          <div className={s.cardHead}>
            <span className="icon-chip icon-chip--sm">
              <Icon name="id" size={20} />
            </span>
            <p className={`t-body-strong ${s.cardHeadTitle}`}>{t("confirm.readTitle")}</p>
          </div>

          {journey.portrait ? (
            <div className={s.portraitRow}>
              <img className={s.portrait} src={journey.portrait} alt={t("confirm.portraitAlt")} />
              <p className={`t-small ${s.portraitNote}`}>{t("confirm.portraitNote")}</p>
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
                    <span className={`t-caption ${s.fieldLabel}`}>{fieldLabel(key)}</span>
                    <span
                      className={`${s.confPill} ${
                        edited ? s.confEdited : f.confidence < LOW_CONFIDENCE ? s.confLow : s.confOk
                      }`}
                    >
                      {edited ? (
                        t("confirm.edited")
                      ) : (
                        <>
                          <span className="u-visually-hidden">{t("confirm.confidence")}</span>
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
          <span>{t("confirm.hint")}</span>
        </p>

        {error ? (
          <p className={`t-small ${s.hint}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            <span>{t("confirm.error")}</span>
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
