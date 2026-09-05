import { useT } from "../lib/i18n";
import { Icon } from "./Icon";

export interface JourneyStep {
  id: string;
  label: string;
}

/** Connected-dot progress spine — always visible on the journey (DESIGN.md). */
export function ProgressSpine({
  steps,
  current,
}: {
  steps: JourneyStep[];
  current: number;
}) {
  const t = useT();
  return (
    <ol className="spine" aria-label={t("steps.progress")}>
      {steps.map((step, i) => {
        const state = i < current ? "done" : i === current ? "current" : "upcoming";
        return (
          <li
            key={step.id}
            className={`spine__step spine__step--${state}`}
            aria-current={i === current ? "step" : undefined}
          >
            <span className="spine__dot" aria-hidden="true">
              {i < current ? <Icon name="check" size={16} strokeWidth={2.6} /> : i + 1}
            </span>
            <span className="spine__label">{step.label}</span>
          </li>
        );
      })}
    </ol>
  );
}
