// Client-side document detection for the live capture overlay.
//
// The old backend exposed a realtime /preprocess/preview detector; the
// serverless API has no such endpoint (rectification happens once, server-side,
// from the quad we send with the upload). So the live bounding box is computed
// here, in the browser, from the camera frame itself:
//
//   1. downscale to a small grayscale buffer (one readback per tick),
//   2. gradient magnitude → a binary edge mask → row/column edge-pixel counts
//      → the longest textured run in each axis = the card's bounding band,
//   3. refine each of the four edges by scanning for the strongest gradient in
//      a band around the box and least-squares fitting a line,
//   4. intersect the four lines → a perspective-aware quad.
//
// Counting edge PIXELS rather than summing gradient is what makes step 2 work:
// a card's own border lines dominate any gradient sum, so a summed projection
// spikes at the two borders and collapses to a sliver instead of spanning the
// card.
//
// Everything is returned in normalized [0..1] frame coordinates so the caller
// can map it to the displayed video (overlay) and to the uploaded JPEG (the
// `corners` the API rectifies from).

const WIDTH = 192; // analysis resolution — cheap enough for a 5 Hz loop

/** Corner quad, clockwise from top-left, in normalized frame coordinates. */
export type Quad = readonly [Point, Point, Point, Point];
export interface Point {
  x: number;
  y: number;
}

export interface FrameAnalysis {
  /** Grayscale buffer, fed back in as `prev` on the next tick for motion. */
  gray: Uint8ClampedArray;
  /** Edge density inside the detected region: ~0 blurry … ~0.15 sharp text. */
  energy: number;
  /** Mean |Δ| against the previous frame: ~0 still, higher while moving. */
  motion: number;
  /** The detected document, or null when nothing card-shaped stands out. */
  quad: Quad | null;
  /** Fraction of the frame width the detection spans (framing feedback). */
  coverage: number;
}

let probe: HTMLCanvasElement | null = null;

/** ID-1 cards are 1.586:1; a passport photo page is ~1.42:1. Anything far
    outside that band is furniture, a hand, or two documents at once. */
const MIN_ASPECT = 1.15;
const MAX_ASPECT = 2.4;
const MIN_COVERAGE = 0.4;

/** Gradient magnitude that counts as an edge pixel (0..510 scale). */
const EDGE_MIN = 18;

export function analyzeFrame(video: HTMLVideoElement, prev: Uint8ClampedArray | null): FrameAnalysis | null {
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!vw || !vh) return null;
  return analyzeSource(video, vw, vh, prev);
}

/** Same pipeline over a still (gallery pick, captured frame): quad detection
    without the motion signal the live loop uses. */
export function analyzeSource(
  source: CanvasImageSource,
  vw: number,
  vh: number,
  prev: Uint8ClampedArray | null,
  width = WIDTH,
): FrameAnalysis | null {
  const w = width;
  const h = Math.max(1, Math.round((width * vh) / vw));

  if (!probe) probe = document.createElement("canvas");
  probe.width = w;
  probe.height = h;
  const ctx = probe.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  ctx.drawImage(source, 0, 0, w, h);
  const { data } = ctx.getImageData(0, 0, w, h);

  const gray = new Uint8ClampedArray(w * h);
  for (let i = 0, p = 0; i < data.length; i += 4, p++) {
    gray[p] = data[i] * 0.299 + data[i + 1] * 0.587 + data[i + 2] * 0.114;
  }

  const grad = new Float32Array(w * h);
  const edges = new Uint8Array(w * h);
  for (let y = 0; y < h - 1; y++) {
    for (let x = 0; x < w - 1; x++) {
      const i = y * w + x;
      const g = Math.abs(gray[i] - gray[i + 1]) + Math.abs(gray[i] - gray[i + w]);
      grad[i] = g;
      if (g >= EDGE_MIN) edges[i] = 1;
    }
  }

  // Edge blob first; when the card sits on a hand the palm's own texture
  // merges them into one non-card-shaped blob, so fall back to brightness —
  // a light card stays separable from the darker hand/table around it.
  const box = boundingBand(edges, w, h) ?? brightBox(gray, w, h);
  const quad = box ? refineQuad(grad, w, h, box) : null;

  // Focus + motion are measured inside the detection when there is one, so a
  // busy background can't fake sharpness; otherwise over the central region.
  const region = box ?? { x0: Math.round(w * 0.12), x1: Math.round(w * 0.88), y0: Math.round(h * 0.2), y1: Math.round(h * 0.8) };
  let edge = 0;
  let move = 0;
  let count = 0;
  for (let y = region.y0; y < region.y1; y++) {
    for (let x = region.x0; x < region.x1; x++) {
      const i = y * w + x;
      edge += edges[i];
      if (prev) move += Math.abs(gray[i] - prev[i]);
      count++;
    }
  }

  return {
    gray,
    // Edge density, not mean gradient: it stays comparable across lighting and
    // drops sharply the moment the frame goes soft.
    energy: count ? edge / count : 0,
    motion: prev && count ? move / count / 255 : 1,
    quad,
    coverage: box ? (box.x1 - box.x0) / w : 0,
  };
}

interface Box {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

/** Brightest-pixels blob, tried at a few luminance percentiles: a generous cut
    bleeds into lit skin around the card, a stingy one splits the card. First
    threshold whose blob passes the card-shape gates wins. Percentile, not
    absolute: works in dim light as long as the card outshines what holds it. */
function brightBox(gray: Uint8ClampedArray, w: number, h: number): Box | null {
  const hist = new Uint32Array(256);
  for (let i = 0; i < gray.length; i++) hist[gray[i]]++;
  for (const pct of [0.88, 0.8, 0.93]) {
    let cum = 0;
    let thr = 255;
    for (let v = 0; v < 256; v++) {
      cum += hist[v];
      if (cum >= gray.length * pct) {
        thr = v;
        break;
      }
    }
    const mask = new Uint8Array(gray.length);
    for (let i = 0; i < gray.length; i++) if (gray[i] >= thr) mask[i] = 1;
    const box = boundingBand(mask, w, h);
    if (box) return box;
  }
  return null;
}

/** Block size for the coarse occupancy grid the blob search runs on. */
const BLOCK = 4;

/** The document as the largest connected blob of texture.
 *
 * The edge mask is reduced to a small occupancy grid (one cell per 4×4 block),
 * closed by one dilation so a card's border, portrait and text lines merge into
 * a single blob, then flood-filled. The largest blob's bounding box is the
 * card; separate clutter in the scene stays a separate blob and loses.
 *
 * Returns null when the biggest blob isn't card-shaped, which is what keeps a
 * hand, a face or a laptop screen from getting a confident green box. */
function boundingBand(edges: Uint8Array, w: number, h: number): Box | null {
  const gw = Math.ceil(w / BLOCK);
  const gh = Math.ceil(h / BLOCK);
  const grid = new Uint8Array(gw * gh);
  for (let y = 0; y < h; y++) {
    const gy = (y / BLOCK) | 0;
    for (let x = 0; x < w; x++) {
      if (edges[y * w + x]) grid[gy * gw + ((x / BLOCK) | 0)] = 1;
    }
  }

  // One dilation: bridges the one-cell gaps between a border line and the
  // nearest text so the card reads as a single blob.
  const closed = new Uint8Array(gw * gh);
  for (let y = 0; y < gh; y++) {
    for (let x = 0; x < gw; x++) {
      if (!grid[y * gw + x]) continue;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx;
          const ny = y + dy;
          if (nx >= 0 && ny >= 0 && nx < gw && ny < gh) closed[ny * gw + nx] = 1;
        }
      }
    }
  }

  // Flood fill (iterative, explicit stack — the grid is at most ~48×36).
  const seen = new Uint8Array(gw * gh);
  const stack: number[] = [];
  let best: Box | null = null;
  let bestArea = 0;
  for (let start = 0; start < closed.length; start++) {
    if (!closed[start] || seen[start]) continue;
    seen[start] = 1;
    stack.length = 0;
    stack.push(start);
    let x0 = gw;
    let x1 = 0;
    let y0 = gh;
    let y1 = 0;
    let area = 0;
    while (stack.length) {
      const i = stack.pop() as number;
      const x = i % gw;
      const y = (i / gw) | 0;
      area++;
      if (x < x0) x0 = x;
      if (x > x1) x1 = x;
      if (y < y0) y0 = y;
      if (y > y1) y1 = y;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx;
          const ny = y + dy;
          if (nx < 0 || ny < 0 || nx >= gw || ny >= gh) continue;
          const j = ny * gw + nx;
          if (closed[j] && !seen[j]) {
            seen[j] = 1;
            stack.push(j);
          }
        }
      }
    }
    if (area > bestArea) {
      bestArea = area;
      best = { x0: x0 * BLOCK, x1: Math.min(w - 1, (x1 + 1) * BLOCK), y0: y0 * BLOCK, y1: Math.min(h - 1, (y1 + 1) * BLOCK) };
    }
  }
  if (!best) return null;

  const bw = best.x1 - best.x0;
  const bh = best.y1 - best.y0;
  if (bw < w * MIN_COVERAGE || bh < 8) return null;
  const aspect = bw / bh;
  if (aspect < MIN_ASPECT || aspect > MAX_ASPECT) return null;
  return best;
}

/** Least-squares fit of the strongest-gradient points along one edge, then
    intersect the four lines. Falls back to the axis-aligned box whenever an
    edge is too weak to fit — a plausible box beats a wrong one. */
function refineQuad(grad: Float32Array, w: number, h: number, box: Box): Quad {
  const band = Math.max(3, Math.round((box.y1 - box.y0) * 0.12));
  const inset = Math.round((box.x1 - box.x0) * 0.12);

  // Horizontal edges: y = a*x + b. Vertical edges: x = a*y + b.
  const top = fitEdge(grad, w, h, "h", box.x0 + inset, box.x1 - inset, box.y0, band);
  const bottom = fitEdge(grad, w, h, "h", box.x0 + inset, box.x1 - inset, box.y1, band);
  const left = fitEdge(grad, w, h, "v", box.y0 + inset, box.y1 - inset, box.x0, band);
  const right = fitEdge(grad, w, h, "v", box.y0 + inset, box.y1 - inset, box.x1, band);

  const corner = (
    horiz: Line | null,
    vert: Line | null,
    fx: number,
    fy: number,
  ): Point => {
    if (!horiz || !vert) return { x: fx / w, y: fy / h };
    // y = a1*x + b1 and x = a2*y + b2 → solve for the crossing.
    const denom = 1 - horiz.a * vert.a;
    if (Math.abs(denom) < 1e-6) return { x: fx / w, y: fy / h };
    const x = (vert.a * horiz.b + vert.b) / denom;
    const y = horiz.a * x + horiz.b;
    if (!Number.isFinite(x) || !Number.isFinite(y)) return { x: fx / w, y: fy / h };
    // Never let a bad fit throw a corner outside the frame.
    return { x: clamp01(x / w), y: clamp01(y / h) };
  };

  return [
    corner(top, left, box.x0, box.y0),
    corner(top, right, box.x1, box.y0),
    corner(bottom, right, box.x1, box.y1),
    corner(bottom, left, box.x0, box.y1),
  ];
}

interface Line {
  a: number;
  b: number;
}

/** Scan a band around `at` for the strongest gradient per line, then fit. */
function fitEdge(
  grad: Float32Array,
  w: number,
  h: number,
  axis: "h" | "v",
  from: number,
  to: number,
  at: number,
  band: number,
): Line | null {
  const pts: Array<[number, number]> = [];
  for (let t = from; t <= to; t += 2) {
    let best = 0;
    let bestAt = -1;
    for (let d = -band; d <= band; d++) {
      const u = at + d;
      const x = axis === "h" ? t : u;
      const y = axis === "h" ? u : t;
      if (x < 0 || y < 0 || x >= w || y >= h) continue;
      const g = grad[y * w + x];
      if (g > best) {
        best = g;
        bestAt = u;
      }
    }
    if (bestAt >= 0 && best > 12) pts.push([t, bestAt]);
  }
  if (pts.length < 8) return null;

  const fit = (sample: Array<[number, number]>): Line | null => {
    let sx = 0;
    let sy = 0;
    let sxx = 0;
    let sxy = 0;
    for (const [t, u] of sample) {
      sx += t;
      sy += u;
      sxx += t * t;
      sxy += t * u;
    }
    const n = sample.length;
    const denom = n * sxx - sx * sx;
    if (Math.abs(denom) < 1e-6) return null;
    const a = (n * sxy - sx * sy) / denom;
    return { a, b: (sy - a * sx) / n };
  };

  const first = fit(pts);
  if (!first) return null;
  // One robustness pass: drop points far off the first fit (text lines and
  // shadows inside the card pull the edge in otherwise).
  const residuals = pts.map(([t, u]) => Math.abs(u - (first.a * t + first.b)));
  const cutoff = 2 * (residuals.reduce((s, r) => s + r, 0) / residuals.length + 0.5);
  const kept = pts.filter((_, i) => residuals[i] <= cutoff);
  if (kept.length < 8) return first;
  return fit(kept) ?? first;
}

function clamp01(v: number): number {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

/** Exponential smoothing so the drawn box glides instead of jittering. */
export function smoothQuad(prev: Quad | null, next: Quad, alpha = 0.45): Quad {
  if (!prev) return next;
  const blend = (a: Point, b: Point): Point => ({
    x: a.x + (b.x - a.x) * alpha,
    y: a.y + (b.y - a.y) * alpha,
  });
  return [blend(prev[0], next[0]), blend(prev[1], next[1]), blend(prev[2], next[2]), blend(prev[3], next[3])];
}

/** Normalized quad → pixel corners of an image of the given size, in the
    [top-left, top-right, bottom-right, bottom-left] order the API rectifies from. */
export function quadToPixels(quad: Quad, width: number, height: number): number[][] {
  return quad.map((p) => [Math.round(p.x * width), Math.round(p.y * height)]);
}
