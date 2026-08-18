import { useEffect, useState, type ReactNode } from "react";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import s from "./Processing.module.css";

interface ProcessingScreenProps {
  title: string;
  /** Rotating sub-labels. Only ever name checks this step actually runs. */
  labels: string[];
  /** Which spine step is live (0 document, 1 selfie, 2 result). */
  step: number;
  /** Something true to look at while waiting (e.g. the scanned document). */
  visual?: ReactNode;
}

/** The shared "we're working on it" frame. Every long call in the journey —
    extraction and the face decision — renders through this, so waiting always
    looks the same to the applicant. */
export function ProcessingScreen({ title, labels, step, visual }: ProcessingScreenProps) {
  const [labelIdx, setLabelIdx] = useState(0);
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    const rotate = setInterval(() => setLabelIdx((i) => i + 1), 2600);
    const slowAt = setTimeout(() => setSlow(true), 10_000);
    return () => {
      clearInterval(rotate);
      clearTimeout(slowAt);
    };
  }, []);

  return (
    <JourneyShell
      steps={[
        { id: "document", label: "Document" },
        { id: "selfie", label: "Selfie" },
        { id: "result", label: "Result" },
      ]}
      current={step}
    >
      <div className={s.wrap}>
        <span className={`motif-hero motif-hero--forest ${s.motif}`} aria-hidden="true">
          <Icon name="shieldCheck" size={40} />
        </span>

        <h1 className={`t-display-lg ${s.title}`}>{title}</h1>

        {visual}

        <div className={s.sweep}>
          <ProcessingIndicator label={labels[labelIdx % labels.length]} />
        </div>

        <p className={`t-body ${s.message}`} aria-live="polite">
          {slow
            ? "This is taking a little longer than usual. Please keep this page open."
            : "This usually takes just a few seconds. Please keep this page open."}
        </p>

        <p className={`t-caption ${s.caption}`}>
          <Icon name="lock" size={14} />
          Please don&apos;t close this page.
        </p>
      </div>
    </JourneyShell>
  );
}
