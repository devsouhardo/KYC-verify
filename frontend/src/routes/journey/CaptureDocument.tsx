import { useEffect, useRef, useState, type ChangeEvent, type PointerEvent as ReactPointerEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { CameraFrame, CameraSelect } from "../../components/CameraFrame";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api, toJpeg, type DocumentSide } from "../../lib/api";
import { sidesFor } from "../../lib/documents";
import { useCamera } from "../../lib/camera";
import { analyzeSource, quadToPixels } from "../../lib/docdetect";
import { journey } from "../../lib/journey";
import { imageQualityMessage, measureImageQuality, type ImageQuality } from "../../lib/image-quality";
import s from "./CaptureDocument.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

interface Pending {
  blob: Blob;
  width: number;
  height: number;
  /** Cropped-to-card preview (bounding box of the detected corners). */
  previewUrl: string;
  /** Full frame, for the corner editor. */
  fullUrl: string;
  corners: number[][] | null;
  quality: ImageQuality | null;
}

/** Quad detection on the captured still — one pass per photo instead of a
    live per-frame loop (which pegged phone CPUs for little gain). Corners are
    in the still's pixel space; the server does the true rectification. */
async function detectCorners(blob: Blob): Promise<number[][] | null> {
  const bmp = await createImageBitmap(blob);
  // Tuned analysis width first; a finer second pass catches cards the coarse
  // grid misses. Stills afford both — this runs once, not per frame.
  const quad =
    analyzeSource(bmp, bmp.width, bmp.height, null)?.quad ??
    analyzeSource(bmp, bmp.width, bmp.height, null, 320)?.quad ??
    null;
  const corners = quad ? quadToPixels(quad, bmp.width, bmp.height) : null;
  bmp.close();
  return corners;
}

/** Preview cropped to the quad's bounding box (+4% margin) so the applicant
    sees the card, not the room. The upload keeps the full frame. */
async function previewUrlFor(blob: Blob, corners: number[][] | null): Promise<string> {
  if (!corners) return URL.createObjectURL(blob);
  const bmp = await createImageBitmap(blob);
  const xs = corners.map((c) => c[0]);
  const ys = corners.map((c) => c[1]);
  const mx = (Math.max(...xs) - Math.min(...xs)) * 0.04;
  const my = (Math.max(...ys) - Math.min(...ys)) * 0.04;
  const x0 = Math.max(0, Math.min(...xs) - mx);
  const y0 = Math.max(0, Math.min(...ys) - my);
  const w = Math.min(bmp.width, Math.max(...xs) + mx) - x0;
  const h = Math.min(bmp.height, Math.max(...ys) + my) - y0;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(w);
  canvas.height = Math.round(h);
  canvas.getContext("2d")?.drawImage(bmp, x0, y0, w, h, 0, 0, w, h);
  bmp.close();
  return new Promise((resolve) =>
    canvas.toBlob((b) => resolve(URL.createObjectURL(b ?? blob)), "image/jpeg", 0.82),
  );
}

/** 16x16 luminance thumbprint — enough to catch "submitted the front again as
    the back" (near-identical photos), cheap enough to not notice. */
async function frameHash(blob: Blob): Promise<number[]> {
  const bmp = await createImageBitmap(blob);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  const ctx = canvas.getContext("2d");
  if (!ctx) return [];
  ctx.drawImage(bmp, 0, 0, 16, 16);
  bmp.close();
  const px = ctx.getImageData(0, 0, 16, 16).data;
  const out: number[] = [];
  for (let i = 0; i < px.length; i += 4) out.push((px[i] + px[i + 1] + px[i + 2]) / 3);
  return out;
}

function hashDistance(a: number[], b: number[]): number {
  if (!a.length || a.length !== b.length) return 255;
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
  return sum / a.length;
}
// ponytail: mean-abs-diff under 6/255 on a 16x16 thumb = essentially the same
// photo. Different sides of the same card on the same table land ~15-40.
const SAME_SIDE_DISTANCE = 6;

/** Which side to shoot, drawn instead of described: front = portrait left +
    text lines; back = text block + barcode strip (BD NID layout). */
function CardSideArt({ back }: { back: boolean }) {
  return (
    <svg viewBox="0 0 86 54" className={s.cardArt} aria-hidden="true">
      <rect x="1.5" y="1.5" width="83" height="51" rx="6" fill="none" stroke="currentColor" strokeWidth="3" />
      {back ? (
        <>
          <line x1="10" y1="13" x2="76" y2="13" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
          <line x1="10" y1="22" x2="64" y2="22" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
          <line x1="10" y1="31" x2="72" y2="31" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
          {[10, 15, 19, 25, 30, 34, 40, 44, 49, 55, 59, 64, 69, 73].map((x) => (
            <line key={x} x1={x} y1="40" x2={x} y2="47" stroke="currentColor" strokeWidth="2" />
          ))}
        </>
      ) : (
        <>
          <rect x="9" y="14" width="20" height="26" rx="2" fill="none" stroke="currentColor" strokeWidth="3" />
          <circle cx="19" cy="23" r="4" fill="currentColor" />
          <path d="M12 38 Q19 30 26 38" fill="currentColor" />
          <line x1="36" y1="17" x2="76" y2="17" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
          <line x1="36" y1="27" x2="68" y2="27" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
          <line x1="36" y1="37" x2="72" y2="37" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
        </>
      )}
    </svg>
  );
}

/** Manual perspective adjust: the full frame with four draggable corner
    handles. Coordinates live in image pixel space (the SVG viewBox), so the
    result feeds the server's rectification unchanged. */
function CornerEditor({
  url,
  width,
  height,
  corners,
  onDone,
  onCancel,
}: {
  url: string;
  width: number;
  height: number;
  corners: number[][];
  onDone: (corners: number[][]) => void;
  onCancel: () => void;
}) {
  const [quad, setQuad] = useState(corners);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const drag = useRef<number | null>(null);
  const r = Math.max(width, height) * 0.03;

  function toImage(e: ReactPointerEvent): [number, number] {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return [0, 0];
    return [
      Math.min(width, Math.max(0, ((e.clientX - rect.left) * width) / rect.width)),
      Math.min(height, Math.max(0, ((e.clientY - rect.top) * height) / rect.height)),
    ];
  }

  return (
    <div className="stack-md">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        className={s.editorSvg}
        onPointerMove={(e) => {
          if (drag.current === null) return;
          const p = toImage(e);
          setQuad((q) => q.map((c, i) => (i === drag.current ? p : c)));
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerLeave={() => (drag.current = null)}
      >
        <image href={url} width={width} height={height} />
        <polygon
          points={quad.map((p) => p.join(",")).join(" ")}
          fill="rgba(159, 232, 112, 0.15)"
          stroke="#9fe870"
          strokeWidth={r / 3}
        />
        {quad.map((p, i) => (
          <circle
            key={i}
            cx={p[0]}
            cy={p[1]}
            r={r}
            strokeWidth={r / 4}
            className={s.editorHandle}
            onPointerDown={(e) => {
              drag.current = i;
              (e.target as Element).setPointerCapture(e.pointerId);
            }}
          />
        ))}
      </svg>
      <p className="t-small">Drag the corners onto the card&apos;s edges.</p>
      <div className="stack-sm">
        <Button block onClick={() => onDone(quad)}>
          Done
        </Button>
        <Button block variant="tertiary" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/** Fallback quad when detection found nothing: an inset frame the user can
    drag from — better than making them guess where handles start. */
function insetQuad(w: number, h: number): number[][] {
  const mx = w * 0.08;
  const my = h * 0.08;
  return [[mx, my], [w - mx, my], [w - mx, h - my], [mx, h - my]];
}

export function CaptureDocument() {
  const navigate = useNavigate();
  const retakeMessage = (useLocation().state as { message?: string } | null)?.message ?? null;
  const { videoRef, status, grab, devices, activeId, selectDevice } = useCamera("environment");

  const sides = sidesFor(journey.documentOption);
  const side: DocumentSide = sides[Math.min(journey.captured.length, sides.length - 1)];
  const back = side === "doc-back";
  const shotNo = Math.min(journey.captured.length, sides.length - 1) + 1;

  const [pending, setPending] = useState<Pending | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [sameSideWarn, setSameSideWarn] = useState(false);
  // Upload starts the moment a photo is confirmed on screen, so the network
  // time overlaps the applicant's own review. Resolves true/false, never throws.
  const uploadJob = useRef<Promise<boolean> | null>(null);
  const frontHash = useRef<number[] | null>(null);

  const cameraReady = status === "ready";
  const noCamera = status === "denied" || status === "unavailable";

  // While the applicant frames the shot, the face service boots + loads its
  // models in the background — /j/extract then hits a warm instance.
  useEffect(() => {
    void api.warmup().catch(() => undefined);
  }, []);

  function startUpload(p: Pending) {
    setUploadPct(0);
    uploadJob.current = api
      .upload(side, p.blob, {
        docType: journey.documentType,
        corners: p.corners ?? undefined,
        onProgress: (f) => setUploadPct(f),
      })
      .then(() => {
        setUploadPct(1);
        return true;
      })
      .catch(() => {
        setUploadPct(null);
        return false;
      });
  }

  async function present(blob: Blob) {
    const bmp = await createImageBitmap(blob);
    const [width, height] = [bmp.width, bmp.height];
    bmp.close();
    const corners = await detectCorners(blob);
    // The level controls the browser pre-check through the session bootstrap;
    // an absent policy deliberately falls back to the legacy defaults.
    const quality = await measureImageQuality(blob, journey.bootstrap?.quality);
    const p: Pending = {
      blob,
      width,
      height,
      corners,
      previewUrl: await previewUrlFor(blob, corners),
      fullUrl: URL.createObjectURL(blob),
      quality,
    };
    setPending(p);
    if (quality?.warnings.length) {
      setError(imageQualityMessage(quality.warnings));
    } else {
      // Do not spend bandwidth on a frame the local pre-check already knows
      // is unreadable. The server gate remains authoritative and still runs
      // for browsers that cannot perform this canvas pass.
      startUpload(p);
    }
    if (back && frontHash.current) {
      setSameSideWarn(hashDistance(frontHash.current, await frameHash(blob)) < SAME_SIDE_DISTANCE);
    }
  }

  async function snap() {
    setError(null);
    setBusy(true);
    try {
      // Full sensor resolution for documents: at 1600 the NID portrait lands
      // ~90px in the rectified card — below the face pipeline's quality floor.
      const shot = await grab(2560);
      await present(shot.blob);
    } catch {
      setError("Couldn't read the camera. Upload a photo instead.");
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!pending) return;
    if (pending.quality?.warnings.length) {
      setError(imageQualityMessage(pending.quality.warnings));
      return;
    }
    setBusy(true);
    setError(null);
    let ok = uploadJob.current ? await uploadJob.current : false;
    if (!ok) {
      // The eager upload failed (flaky network): one visible retry.
      try {
        await api.upload(side, pending.blob, {
          docType: journey.documentType,
          corners: pending.corners ?? undefined,
          onProgress: (f) => setUploadPct(f),
        });
        ok = true;
      } catch {
        setError("Upload couldn't reach verification. Check your connection and try again.");
      }
    }
    setBusy(false);
    if (!ok) return;
    if (!back) {
      frontHash.current = await frameHash(pending.blob);
      // Hand the preview to the extracting screen (scan-line visual); the
      // object URL's ownership moves, so clearPending must not revoke it.
      if (journey.docPreview) URL.revokeObjectURL(journey.docPreview);
      journey.docPreview = pending.previewUrl;
    }
    journey.captured = [...journey.captured, side];
    clearPending();
    if (journey.captured.length >= sides.length) navigate("/extracting");
  }

  function clearPending() {
    setPending((p) => {
      if (p) {
        if (p.previewUrl !== journey.docPreview) URL.revokeObjectURL(p.previewUrl);
        URL.revokeObjectURL(p.fullUrl);
      }
      return null;
    });
    setEditing(false);
    setSameSideWarn(false);
    setUploadPct(null);
    uploadJob.current = null;
  }

  async function onFilePicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow re-picking the same file after a retake
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      await present(await toJpeg(file));
    } catch {
      setError("That file couldn't be read. Try another photo.");
    } finally {
      setBusy(false);
    }
  }

  async function applyCorners(corners: number[][]) {
    if (!pending) return;
    URL.revokeObjectURL(pending.previewUrl);
    const p: Pending = { ...pending, corners, previewUrl: await previewUrlFor(pending.blob, corners) };
    setPending(p);
    setEditing(false);
    if (!p.quality?.warnings.length) startUpload(p); // re-mint: corners travel with the upload
  }

  const sideLabel = back ? "back of your ID" : sides.length > 1 ? "front of your ID" : "photo page";

  // ---- Manual corner adjustment ----
  if (pending && editing) {
    return (
      <JourneyShell steps={STEPS} current={0} onBack={() => setEditing(false)}>
        <div className="stack-lg">
          <h1 className={`t-h1 ${s.title}`}>Adjust the corners</h1>
          <CornerEditor
            url={pending.fullUrl}
            width={pending.width}
            height={pending.height}
            corners={pending.corners ?? insetQuad(pending.width, pending.height)}
            onDone={(q) => void applyCorners(q)}
            onCancel={() => setEditing(false)}
          />
        </div>
      </JourneyShell>
    );
  }

  // ---- Confirm the shot before moving on (upload already racing ahead) ----
  if (pending) {
    return (
      <JourneyShell
        steps={STEPS}
        current={0}
        onBack={clearPending}
        footer={
          <div className="stack-sm">
            <Button block loading={busy} disabled={Boolean(pending.quality?.warnings.length)} onClick={() => void confirm()}>
              Use this photo
            </Button>
            <Button block variant="secondary" disabled={busy} onClick={() => setEditing(true)}>
              Adjust corners
            </Button>
            <Button block variant="tertiary" disabled={busy} onClick={clearPending}>
              Retake
            </Button>
          </div>
        }
      >
        <div className="stack-lg">
          <div className="stack-sm">
            <h1 className={`t-h1 ${s.title}`}>Check your photo</h1>
            <p className="t-body-lg">
              Is the {sideLabel} sharp, flat and fully inside the frame?
            </p>
          </div>
          <img className={s.preview} src={pending.previewUrl} alt="The ID photo you just captured" />
          <p className={`t-caption ${s.cropNote}`}>
            {pending.corners
              ? "Auto-cropped to the detected card — Adjust corners if it looks off."
              : "Couldn't find the card edges automatically — use Adjust corners to mark them."}
          </p>
          {uploadPct !== null ? (
            <div
              className={s.uploadBar}
              role="progressbar"
              aria-valuenow={Math.round(uploadPct * 100)}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Upload progress"
            >
              <span className={s.uploadFill} style={{ transform: `scaleX(${uploadPct})` }} />
            </div>
          ) : null}
          {sameSideWarn ? (
            <p className={`${s.note} ${s.noteRetake} t-body`} role="alert">
              <Icon name="retake" size={20} className={s.noteIcon} />
              <span>This looks like the front again — flip the card over and retake.</span>
            </p>
          ) : null}
          {error ? (
            <p className={`${s.note} ${s.noteError} t-body`} role="alert">
              <Icon name="alert" size={20} className={s.noteIcon} />
              <span>{error}</span>
            </p>
          ) : null}
        </div>
      </JourneyShell>
    );
  }

  return (
    <JourneyShell
      steps={STEPS}
      current={0}
      footer={
        <div className="stack-sm">
          {!noCamera ? (
            <Button block loading={busy} disabled={!cameraReady} onClick={() => void snap()}>
              Take photo
            </Button>
          ) : null}
          <Button block variant={noCamera ? "primary" : "secondary"} disabled={busy}>
            <label className={s.uploadLabel}>
              Upload a photo instead
              {/* No `capture` attribute: that forces the OS camera app. This path is
                  the ALTERNATIVE to the camera — let the user pick from gallery/files. */}
              <input type="file" accept="image/*" hidden onChange={(e) => void onFilePicked(e)} />
            </label>
          </Button>
        </div>
      }
    >
      <div className="stack-lg">
        <div className={s.sideRow}>
          <span className={`${s.sideBadge} ${back ? s.sideBadgeBack : ""}`}>
            <CardSideArt back={back} />
          </span>
          <div>
            <h1 className={`t-h1 ${s.title}`}>{back ? "Now the back" : `Photograph the ${sideLabel}`}</h1>
            {sides.length > 1 ? (
              <p className={`t-caption ${s.stepChip}`}>
                Photo {shotNo} of {sides.length} · {back ? "BACK side" : "FRONT side"}
              </p>
            ) : null}
          </div>
        </div>
        <p className="t-body-lg">
          {back
            ? "Flip your card over. Fit the back inside the box and take the photo."
            : "Fit your ID inside the box and take the photo."}
        </p>

        <CameraFrame
          shape="rect"
          videoRef={videoRef}
          guideBox={cameraReady}
          guidance={
            busy ? "Capturing…" : status === "starting" ? "Starting camera…" : noCamera ? "Camera unavailable — upload a photo" : back ? "Back side — fit it in the box" : "Front side — fit it in the box"
          }
          action={!noCamera ? <CameraSelect devices={devices} activeId={activeId} onSelect={selectDevice} /> : null}
        >
          {!cameraReady ? <span className={s.silhouette} aria-hidden="true" /> : null}
          {/* Ghost of the side we need, inside the aligner: read the picture,
              not the text. */}
          {cameraReady ? (
            <span className={s.sideGhost} aria-hidden="true">
              <CardSideArt back={back} />
            </span>
          ) : null}
        </CameraFrame>

        {retakeMessage ? (
          <p className={`${s.note} ${s.noteRetake} t-body`} role="status">
            <Icon name="retake" size={20} className={s.noteIcon} />
            <span>{retakeMessage}</span>
          </p>
        ) : null}

        {error ? (
          <p className={`${s.note} ${s.noteError} t-body`} role="alert">
            <Icon name="alert" size={20} className={s.noteIcon} />
            <span>{error}</span>
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
