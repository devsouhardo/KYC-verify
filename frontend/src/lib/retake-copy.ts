// Copy for sending an applicant back to the capture screen after /j/extract
// rejects a photo. The server sends a `reason` and, for a quality rejection,
// a `quality_reason` code; the applicant only ever sees the sentence for it —
// never the code, never a score (docs/ux-flow.html, S5 retake gate).

import { t, type Key } from "./i18n.ts";

export type QualityReason = "blur" | "glare" | "crop";

const QUALITY_COPY: Record<QualityReason, Key> = {
  blur: "retake.blur",
  glare: "retake.glare",
  crop: "retake.crop",
};

const REASON_COPY: Record<string, Key> = {
  wrong_document: "retake.wrongDocument",
  unreadable: "retake.unreadable",
};

/** The one line the capture screen shows for a rejected extraction. A known
    quality code wins; an unknown or missing code falls back to the generic
    unreadable line so a new server code never leaks through as raw text. */
export function retakeCopy(res: { reason: string; quality_reason?: string | null }): string {
  const quality = res.quality_reason;
  if (quality && quality in QUALITY_COPY) return t(QUALITY_COPY[quality as QualityReason]);
  return t(REASON_COPY[res.reason] ?? REASON_COPY.unreadable);
}
