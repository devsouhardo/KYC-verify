import { useEffect, useState, type ReactNode } from "react";
import { Icon } from "../../components/Icon";
import { JourneyShell, useJourneySteps } from "../../components/JourneyShell";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import { useT } from "../../lib/i18n";
import s from "./Processing.module.css";

interface ProcessingScreenProps {
  title: string;
  /** Rotating sub-labels. Only ever name checks this step actually runs. */
  labels: string[];
  /** Which spine step is live (0 document, 1 selfie, 2 result). */
  step: number;
  /** Something true to look at while waiting (e.g. the scanned document). */
  visual?: ReactNode;
  /** True once a decision email is on file (G9.2, from journey.bootstrap):
      swaps the "keep this page open" caution for permission to leave. */
  closable?: boolean;
}

/** The shared "we're working on it" frame. Every long call in the journey —
    extraction and the face decision — renders through this, so waiting always
    looks the same to the applicant. */
export function ProcessingScreen({ title, labels, step, visual, closable = false }: ProcessingScreenProps) {
  const [labelIdx, setLabelIdx] = useState(0);
  const [slow, setSlow] = useState(false);
  const t = useT();
  const steps = useJourneySteps();

  useEffect(() => {
    const rotate = setInterval(() => setLabelIdx((i) => i + 1), 2600);
    const slowAt = setTimeout(() => setSlow(true), 10_000);
    return () => {
      clearInterval(rotate);
      clearTimeout(slowAt);
    };
  }, []);

  return (
    <JourneyShell steps={steps} current={step}>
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
          {closable ? t("processing.closable") : slow ? t("processing.slow") : t("processing.usual")}
        </p>

        <p className={`t-caption ${s.caption}`}>
          <Icon name="lock" size={14} />
          {closable ? t("common.closePage") : t("processing.dontClose")}
        </p>
      </div>
    </JourneyShell>
  );
}
