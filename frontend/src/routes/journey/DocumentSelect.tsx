import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import type { DocumentType } from "../../lib/api";
import { journey } from "../../lib/journey";
import s from "./DocumentSelect.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

/** Present a registry ID without maintaining a second client-side catalogue.
    The exact ID remains the radio value sent back to the API. */
function documentLabel(type: DocumentType): string {
  return type
    .split("_")
    .filter(Boolean)
    .map((part) => part[0].toUpperCase() + part.slice(1))
    .join(" ");
}

export function DocumentSelect() {
  const navigate = useNavigate();
  const [selected, setSelected] = useState<DocumentType | "">("");

  // The API owns the enabled registry and level selection. Do not filter this
  // list through a stale client allowlist; wave additions must appear here on
  // their first session. Keep only the legacy fallback for a pre-bootstrap
  // render before ResolveSession has populated journey.bootstrap.
  const docs: DocumentType[] = journey.bootstrap?.documents ?? ["bd_nid_smart"];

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
          Continue
        </Button>
      }
    >
      <div className="stack-lg">
        <div className="stack-sm">
          <h1 className="t-display-lg" id="doc-heading">
            Which ID will you use?
          </h1>
          <p className="t-body-lg">Pick the document you have with you.</p>
        </div>

        <div className={`${s.group} stagger`} role="radiogroup" aria-labelledby="doc-heading">
          {docs.map((type) => {
            const isSel = selected === type;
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
                    <Icon name="id" size={24} />
                  </span>
                  <span className={s.text}>
                    <span className={`t-body-strong ${s.name}`}>{documentLabel(type)}</span>
                    <span className={`t-small ${s.note}`}>We&apos;ll guide you through the required photos.</span>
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
            Choose a document type to continue.
          </p>
        ) : null}

        <p className={`t-small ${s.fine}`}>
          Don&apos;t see your document? Contact the company that sent you this link.
        </p>
      </div>
    </JourneyShell>
  );
}
