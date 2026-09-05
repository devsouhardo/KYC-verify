// Copy for sending an applicant back to the capture screen after /j/extract
// rejects a photo. The server sends a `reason` and, for a quality rejection,
// a `quality_reason` code; the applicant only ever sees the sentence for it —
// never the code, never a score (docs/ux-flow.html, S5 retake gate).

export type QualityReason = "blur" | "glare" | "crop";

const QUALITY_COPY: Record<QualityReason, string> = {
  blur: "That photo came out blurry. Hold still and try again.",
  glare: "There's glare on your ID. Tilt it away from the light.",
  crop: "Your ID is cut off. Fit the whole card in the frame.",
};

const REASON_COPY: Record<string, string> = {
  wrong_document: "That doesn't look like the ID you chose. Photograph the document you selected.",
  unreadable: "We couldn't read your ID. Try again in better light, with less glare.",
};

/** The one line the capture screen shows for a rejected extraction. A known
    quality code wins; an unknown or missing code falls back to the generic
    unreadable line so a new server code never leaks through as raw text. */
export function retakeCopy(res: { reason: string; quality_reason?: string | null }): string {
  const quality = res.quality_reason;
  if (quality && quality in QUALITY_COPY) return QUALITY_COPY[quality as QualityReason];
  return REASON_COPY[res.reason] ?? REASON_COPY.unreadable;
}
