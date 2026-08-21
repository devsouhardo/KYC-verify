import type { Screening } from "./api";

/** Which of the three things a screening record can be saying.

    `required` and `checked` are separate questions and only the pair answers
    either: unchecked reads the same for a level that never asked and a level
    that asked and did not get one. A regulator reads those very differently,
    and so should the person resolving the review — so the states are decided
    here, once, rather than inferred from an absence at each render. */
export type ScreeningState = {
  kind: "hit" | "clear" | "gap";
  label: string;
};

/** -> null when the level never asked for a screening, which is the common
    case and renders nothing at all. */
export function screeningState(screening: Screening): ScreeningState | null {
  if (!screening.required) return null;
  if (!screening.checked) return { kind: "gap", label: "Not screened" };
  const hits = screening.hits.length;
  if (!hits) return { kind: "clear", label: "No matches" };
  return { kind: "hit", label: `${hits} possible match${hits > 1 ? "es" : ""}` };
}
