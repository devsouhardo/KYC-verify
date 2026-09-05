import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { JourneyShell, useJourneySteps } from "../../components/JourneyShell";
import type { DocumentType } from "../../lib/api";
import { documentIcon, documentLabel, documentNote, documentOption } from "../../lib/documents";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./DocumentSelect.module.css";

export function DocumentSelect() {
  const navigate = useNavigate();
  const [selected, setSelected] = useState<DocumentType | "">("");
  const t = useT();
  const STEPS = useJourneySteps();

  // The API owns the enabled registry and level selection: the list is what
  // the bootstrap says, labelled by what the bootstrap says, so a wave
  // addition appears here on its first session with no client change.
  const docs: DocumentType[] = journey.bootstrap?.documents ?? [];
  const options = journey.bootstrap?.document_options;

  // A single allowed document is not a choice — don't make the applicant tap
  // through a one-option list.
  useEffect(() => {
    if (docs.length === 1) {
      journey.documentType = docs[0];
      journey.captured = [];
      navigate("/capture", { replace: true });
    }
  }, [docs, navigate]);
  if (docs.length === 1) return null;

  return (
    <JourneyShell
      steps={STEPS}
      current={0}
      footer={
        <Button
          block
          disabled={!selected}
          aria-describedby={!selected ? "doc-hint" : undefined}
          onClick={() => {
            if (!selected) return;
            journey.documentType = selected;
            journey.captured = [];
            navigate("/capture");
          }}
        >
          {t("common.continue")}
        </Button>
      }
    >
      <div className="stack-lg">
        <div className="stack-sm">
          <h1 className="t-display-lg" id="doc-heading">
            {t("document.title")}
          </h1>
          <p className="t-body-lg">{t("document.lede")}</p>
        </div>

        <div className={`${s.group} stagger`} role="radiogroup" aria-labelledby="doc-heading">
          {docs.map((type) => {
            const isSel = selected === type;
            const option = documentOption(options, type);
            return (
              <label key={type} className={s.option}>
                <input
                  type="radio"
                  name="doctype"
                  value={type}
                  className={s.radio}
                  checked={isSel}
                  onChange={() => setSelected(type)}
                />
                <span className={`${s.card} ${isSel ? s.selected : ""}`}>
                  <span className="icon-chip" aria-hidden="true">
                    <Icon name={documentIcon(option?.class)} size={24} />
                  </span>
                  <span className={s.text}>
                    <span className={`t-body-strong ${s.name}`}>{documentLabel(options, type)}</span>
                    <span className={`t-small ${s.note}`}>{documentNote(option)}</span>
                  </span>
                  <span className={`${s.dot} ${isSel ? s.dotOn : ""}`} aria-hidden="true">
                    <Icon name="check" size={16} />
                  </span>
                </span>
              </label>
            );
          })}
        </div>

        {!selected ? (
          <p id="doc-hint" className={`t-small ${s.hint}`}>
            {t("document.hint")}
          </p>
        ) : null}

        <p className={`t-small ${s.fine}`}>{t("document.fine")}</p>
      </div>
    </JourneyShell>
  );
}
