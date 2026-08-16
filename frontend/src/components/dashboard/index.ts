export { Bento, Cell } from "./Bento";
export { StatTile } from "./StatTile";
export { Donut, Legend, SegmentBar, Sparkbars, BreakdownBars, RiskChip } from "./charts";
export type { Segment, BreakItem } from "./charts";
export { Skeleton, SkeletonTiles, SkeletonTable } from "./Skeleton";

/** Colour per verification-outcome bucket — the semantic families (DESIGN.md),
    never the brand lime. Shared by every chart + status indicator. */
export const OUTCOME_COLOR = {
  approved: "var(--positive)",
  rejected: "var(--negative)",
  review: "var(--warning)",
  processing: "var(--mute)",
} as const;
