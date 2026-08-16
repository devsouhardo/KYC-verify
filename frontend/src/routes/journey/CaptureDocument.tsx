import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { CameraFrame, CameraSelect } from "../../components/CameraFrame";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api, sidesFor, toJpeg, type DocumentSide } from "../../lib/api";
import { useCamera } from "../../lib/camera";
import { analyzeFrame, quadToPixels, smoothQuad, type Quad } from "../../lib/docdetect";
import { journey } from "../../lib/journey";
import s from "./CaptureDocument.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

// Auto-capture tuning (device-dependent — calibration knobs, not magic numbers).
const SAMPLE_MS = 200;
const ENERGY_MIN = 0.03; // edge-density focus floor; raise if it snaps on blur
const MOTION_MAX = 0.02; // steadiness threshold; lower = must hold stiller
const STEADY_SAMPLES = 5; // consecutive good samples (~1 s) before it auto-snaps

const LOCK_COLOR = "#9fe870";
const SEEK_COLOR = "#ffc091";

/** Normalized frame coords → displayed video coords (the preview is object-fit: cover). */
function coverMap(video: HTMLVideoElement) {
  const cw = video.clientWidth;
  const ch = video.clientHeight;
  const vw = video.videoWidth || cw;
  const vh = video.videoHeight || ch;
  const scale = Math.max(cw / vw, ch / vh);
  const offX = (cw - vw * scale) / 2;
  const offY = (ch - vh * scale) / 2;
  return (p: { x: number; y: number }): [number, number] => [
    p.x * vw * scale + offX,
    p.y * vh * scale + offY,
  ];
}

interface Pending {
  blob: Blob;
  previewUrl: string;
  corners: number[][] | null;
}

export function CaptureDocument() {
  const navigate = useNavigate();
  const retakeMessage = (useLocation().state as { message?: string } | null)?.message ?? null;
  const { videoRef, status, grab, devices, activeId, selectDevice } = useCamera("environment");

  const sides = sidesFor(journey.documentType);
  const side: DocumentSide = sides[Math.min(journey.captured.length, sides.length - 1)];

  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [aligned, setAligned] = useState(false);
  const [holdLeft, setHoldLeft] = useState(0);

  const cameraReady = status === "ready";
  const noCamera = status === "denied" || status === "unavailable";

  // Detection bookkeeping (refs so the sampling interval always sees fresh values).
  const prevGray = useRef<Uint8ClampedArray | null>(null);
  const quadRef = useRef<Quad | null>(null);
  const steady = useRef(0);
  const armed = useRef(false); // fire once per alignment; re-arm only after it drifts
  const captureRef = useRef<() => void>(() => {});
  const overlayRef = useRef<HTMLCanvasElement | null>(null);

  /** Snap the current frame together with the detected quad. The corner set is
      what lets the API rectify the card flat, so it travels with the upload. */
  async function snap() {
    setError(null);
    setBusy(true);
    try {
      const shot = await grab(1600);
      const quad = quadRef.current;
      setPending({
        blob: shot.blob,
        previewUrl: URL.createObjectURL(shot.blob),
        corners: quad ? quadToPixels(quad, shot.width, shot.height) : null,
      });
    } catch {
      setError("Couldn't read the camera. Upload a photo instead.");
    } finally {
      setBusy(false);
    }
  }
  captureRef.current = () => void snap();

  async function upload(blob: Blob, corners: number[][] | null) {
    setBusy(true);
    setError(null);
    try {
      await api.upload(side, blob, { docType: journey.documentType, corners: corners ?? undefined });
    } catch {
      setError("Upload couldn't reach verification. Check your connection and try again.");
      setBusy(false);
      return;
    }
    journey.captured = [...journey.captured, side];
    setBusy(false);
    clearPending();
    if (journey.captured.length >= sides.length) navigate("/extracting");
  }

  function clearPending() {
    setPending((p) => {
      if (p) URL.revokeObjectURL(p.previewUrl);
      return null;
    });
    prevGray.current = null;
    steady.current = 0;
    armed.current = false;
  }

  async function onFilePicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow re-picking the same file after a retake
    if (!file) return;
    setBusy(true);
    try {
      // A gallery pick has no detected quad — the API falls back to server-side
      // corner detection, which is exactly what that path is for.
      const jpeg = await toJpeg(file);
      await upload(jpeg, null);
    } catch {
      setError("That file couldn't be read. Try another photo.");
      setBusy(false);
    }
  }

  // Live detection + auto-capture: one canvas readback per tick feeds both the
  // edge overlay and the focus/steadiness gate. The manual Capture button stays
  // as a fallback for when the heuristic won't settle.
  useEffect(() => {
    prevGray.current = null;
    quadRef.current = null;
    steady.current = 0;
    armed.current = false;
    setAligned(false);
    setHoldLeft(0);
    if (!cameraReady || busy || noCamera || pending) return;

    const clear = () => {
      const cv = overlayRef.current;
      cv?.getContext("2d")?.clearRect(0, 0, cv.width, cv.height);
    };

    const draw = (quad: Quad, locked: boolean) => {
      const cv = overlayRef.current;
      const video = videoRef.current;
      if (!cv || !video) return;
      const dpr = window.devicePixelRatio || 1;
      cv.width = video.clientWidth * dpr;
      cv.height = video.clientHeight * dpr;
      cv.style.width = `${video.clientWidth}px`;
      cv.style.height = `${video.clientHeight}px`;
      const ctx = cv.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, video.clientWidth, video.clientHeight);
      const map = coverMap(video);
      ctx.beginPath();
      quad.forEach((p, i) => {
        const [x, y] = map(p);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.closePath();
      ctx.lineWidth = 3;
      ctx.strokeStyle = locked ? LOCK_COLOR : SEEK_COLOR;
      ctx.fillStyle = locked ? "rgba(159, 232, 112, 0.12)" : "rgba(255, 192, 145, 0.10)";
      ctx.fill();
      ctx.stroke();
    };

    const id = setInterval(() => {
      const v = videoRef.current;
      if (!v || document.hidden) return;
      const sample = analyzeFrame(v, prevGray.current);
      if (!sample) return;
      prevGray.current = sample.gray;

      if (!sample.quad) {
        quadRef.current = null;
        clear();
        steady.current = 0;
        armed.current = true;
        setAligned(false);
        setHoldLeft(0);
        return;
      }
      const quad = smoothQuad(quadRef.current, sample.quad);
      quadRef.current = quad;

      const focused = sample.energy >= ENERGY_MIN;
      const ok = focused && sample.motion <= MOTION_MAX;
      if (!ok) armed.current = true; // re-arm once the ID moves or blurs
      steady.current = ok ? steady.current + 1 : 0;
      draw(quad, ok);
      setAligned(focused);
      setHoldLeft(ok && armed.current ? Math.max(0, STEADY_SAMPLES - steady.current) : 0);

      if (ok && armed.current && steady.current >= STEADY_SAMPLES) {
        armed.current = false;
        steady.current = 0;
        captureRef.current();
      }
    }, SAMPLE_MS);

    return () => {
      clearInterval(id);
      clear();
    };
  }, [cameraReady, busy, noCamera, pending, videoRef]);

  useEffect(() => () => clearPending(), []);

  const sideLabel =
    side === "doc-back" ? "back of your ID" : sides.length > 1 ? "front of your ID" : "photo page";

  const guidance = busy
    ? "Capturing…"
    : status === "starting"
      ? "Starting camera…"
      : noCamera
        ? "Camera unavailable — upload a photo"
        : aligned
          ? holdLeft > 0
            ? `Hold steady… ${holdLeft}`
            : "Hold steady…"
          : "Fit your ID inside the box";

  // ---- Confirm the shot before it leaves the device ----
  if (pending) {
    return (
      <JourneyShell
        steps={STEPS}
        current={0}
        onBack={clearPending}
        footer={
          <div className="stack-sm">
            <Button block loading={busy} onClick={() => void upload(pending.blob, pending.corners)}>
              Use this photo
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
            <p className="t-body-lg">Is your ID sharp, flat and fully inside the frame?</p>
          </div>
          <img className={s.preview} src={pending.previewUrl} alt="The ID photo you just captured" />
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
              Capture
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
        <div className="stack-sm">
          <h1 className={`t-h1 ${s.title}`}>Photograph the {sideLabel}</h1>
          <p className="t-body-lg">
            Fit your ID inside the box and hold steady — we&apos;ll capture it automatically.
          </p>
        </div>

        <CameraFrame
          shape="rect"
          videoRef={videoRef}
          guideBox={cameraReady}
          locked={aligned && !busy}
          guidance={guidance}
          action={!noCamera ? <CameraSelect devices={devices} activeId={activeId} onSelect={selectDevice} /> : null}
        >
          {!cameraReady ? <span className={s.silhouette} aria-hidden="true" /> : null}
          {/* Detected document edges, computed on-device from the camera frame. */}
          <canvas ref={overlayRef} className={s.edgeOverlay} aria-hidden="true" />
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
