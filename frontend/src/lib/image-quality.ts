import type { CaptureQualityPolicy } from "./api/types";

/**
 * Image capture settings shared by the document and selfie paths.
 *
 * 0.82 is the measured knee on the G1.1 fixture set: it cuts the median JPEG
 * upload by about a quarter from the existing document-camera 0.92 while
 * preserving the OCR marker accuracy of the higher quality points.
 */
export const CAPTURE_JPEG_QUALITY = 0.82;

/** The small analysis image keeps the pre-check cheap on mobile CPUs. */
const ANALYSIS_MAX_SIDE = 320;

/**
 * The thresholds are deliberately conservative and only reject a clearly
 * unreadable frame. The server remains the source of truth for quality; a
 * browser that cannot decode a capture fails open and lets the server decide.
 *
 * These values are separated on the G1.1 fixture set: clean blur variance is
 * >= 2606 and blur-tier variance is <= 74; clean glare ratio is <= 0.001 and
 * glare-tier ratio is >= 0.139 at this analysis size.
 */
export const CLIENT_BLUR_MIN = 180;
export const CLIENT_GLARE_MAX = 0.08;

/** Legacy/default policy for sessions whose bootstrap predates this field. */
const FALLBACK_QUALITY_POLICY: CaptureQualityPolicy = {
  blur_min: CLIENT_BLUR_MIN,
  glare_max: CLIENT_GLARE_MAX,
};

export type ImageQualityWarning = "blur" | "glare";

export interface ImageQuality {
  blurVariance: number;
  glareRatio: number;
  warnings: ImageQualityWarning[];
}

/** Pure scoring function so the capture policy can be tested without a DOM. */
export function scoreImageQuality(
  blurVariance: number,
  glareRatio: number,
  policy: CaptureQualityPolicy = FALLBACK_QUALITY_POLICY,
): ImageQuality {
  const warnings: ImageQualityWarning[] = [];
  if (blurVariance < policy.blur_min) warnings.push("blur");
  if (glareRatio > policy.glare_max) warnings.push("glare");
  return { blurVariance, glareRatio, warnings };
}

/**
 * Measure a decoded still with the same cheap signals as the server quality
 * gate: Laplacian variance for blur and saturated-pixel ratio for glare.
 * Returns null when the browser cannot provide a canvas/bitmap, so a browser
 * capability gap never strands an applicant.
 */
export async function measureImageQuality(blob: Blob, policy?: CaptureQualityPolicy): Promise<ImageQuality | null> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(blob);
  } catch {
    return null;
  }

  const scale = Math.min(1, ANALYSIS_MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(3, Math.round(bitmap.width * scale));
  const height = Math.max(3, Math.round(bitmap.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) {
    bitmap.close();
    return null;
  }

  context.drawImage(bitmap, 0, 0, width, height);
  bitmap.close();

  let pixels: ImageData;
  try {
    pixels = context.getImageData(0, 0, width, height);
  } catch {
    return null;
  }

  const luminance = new Float32Array(width * height);
  let bright = 0;
  for (let i = 0, p = 0; i < luminance.length; i++, p += 4) {
    const value = 0.299 * pixels.data[p] + 0.587 * pixels.data[p + 1] + 0.114 * pixels.data[p + 2];
    luminance[i] = value;
    if (value >= 245) bright++;
  }

  // 4-neighbour Laplacian. Variance is translation-invariant and avoids a
  // hard-coded scene brightness threshold for blur.
  let sum = 0;
  let sumSquares = 0;
  let count = 0;
  for (let y = 1; y < height - 1; y++) {
    const row = y * width;
    for (let x = 1; x < width - 1; x++) {
      const center = luminance[row + x];
      const laplacian =
        4 * center - luminance[row + x - 1] - luminance[row + x + 1] - luminance[row - width + x] - luminance[row + width + x];
      sum += laplacian;
      sumSquares += laplacian * laplacian;
      count++;
    }
  }
  const mean = count ? sum / count : 0;
  const blurVariance = count ? Math.max(0, sumSquares / count - mean * mean) : 0;
  return scoreImageQuality(blurVariance, bright / luminance.length, policy);
}

export function imageQualityMessage(warnings: ImageQualityWarning[]): string {
  if (warnings.includes("blur") && warnings.includes("glare")) {
    return "This photo is blurry and has too much glare. Hold still and move away from bright reflections, then retake it.";
  }
  if (warnings.includes("blur")) return "This photo looks blurry. Hold still and retake it in good light.";
  return "There is too much glare on this photo. Move away from bright reflections and retake it.";
}
