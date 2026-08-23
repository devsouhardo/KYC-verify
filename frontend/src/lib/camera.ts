// Real camera capture via getUserMedia. Camera steps only run on mobile
// (App routes them through PhoneOnly), where a rear/front camera exists.
// grabFrame paints the current <video> frame to a canvas and returns a JPEG.

import { useCallback, useEffect, useRef, useState } from "react";
import { CAPTURE_JPEG_QUALITY } from "./image-quality";

export type CameraStatus = "starting" | "ready" | "denied" | "unavailable";

export interface CameraDevice {
  id: string;
  label: string;
}

/** A captured frame plus the pixel size it was encoded at — the auto-capture
    quad has to be expressed in exactly these coordinates for the API to
    rectify from it. */
export interface Capture {
  blob: Blob;
  width: number;
  height: number;
}

/** True when a captured frame is essentially black — cameras hand these back
    while the stream warms up (frame 0 of a burst, camera re-attach). Sampled
    on a 16x16 downscale, so it costs nothing. */
export async function isBlackFrame(blob: Blob): Promise<boolean> {
  const bmp = await createImageBitmap(blob);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  const ctx = canvas.getContext("2d");
  if (!ctx) return false;
  ctx.drawImage(bmp, 0, 0, 16, 16);
  bmp.close();
  const px = ctx.getImageData(0, 0, 16, 16).data;
  let sum = 0;
  for (let i = 0; i < px.length; i += 4) sum += px[i] + px[i + 1] + px[i + 2];
  return sum / (px.length * 0.75) < 10;
}

/** Mean luminance (0-255) of the current video frame, or null before frames
    arrive. Drives the "too dark" hint before a doomed selfie attempt starts. */
export function videoLuminance(video: HTMLVideoElement): number | null {
  if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) return null;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 16;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(video, 0, 0, 16, 16);
  const px = ctx.getImageData(0, 0, 16, 16).data;
  let sum = 0;
  for (let i = 0; i < px.length; i += 4) sum += px[i] + px[i + 1] + px[i + 2];
  return sum / (px.length * 0.75);
}

export function grabFrame(video: HTMLVideoElement, maxSide = 1600, quality = CAPTURE_JPEG_QUALITY): Promise<Capture> {
  const vw = video.videoWidth || 720;
  const vh = video.videoHeight || 1280;
  const scale = Math.min(1, maxSide / Math.max(vw, vh));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(vw * scale);
  canvas.height = Math.round(vh * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) return Promise.reject(new Error("no 2d context"));
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (b) => (b ? resolve({ blob: b, width: canvas.width, height: canvas.height }) : reject(new Error("toBlob failed"))),
      "image/jpeg",
      quality,
    ),
  );
}

/** Manages a MediaStream bound to a <video>. facing: 'environment' (document) or
    'user' (selfie); an explicit device selection (deviceId) overrides facing so a
    phone with several rear lenses can be cycled with cycleCamera(). */
export function useCamera(facing: "environment" | "user") {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [status, setStatus] = useState<CameraStatus>("starting");
  const [devices, setDevices] = useState<CameraDevice[]>([]);
  const [deviceId, setDeviceId] = useState<string | null>(null); // explicit pick, null → facingMode
  const [activeId, setActiveId] = useState<string | null>(null); // camera actually streaming
  const [attempt, setAttempt] = useState(0); // bump = drop the stream and re-acquire
  const cleanupEnum = useRef<() => void>(() => {});

  useEffect(() => {
    let cancelled = false;
    if (!navigator.mediaDevices?.getUserMedia) {
      setStatus("unavailable");
      return;
    }
    setStatus("starting");
    // Resolution matters: without constraints many phones hand over 640×480,
    // which leaves the NID portrait ~70 px tall — unusable for OCR and face
    // match alike. `ideal` degrades gracefully on cameras that can't reach it.
    const quality = { width: { ideal: 2560 }, height: { ideal: 1440 } };
    const video: MediaTrackConstraints = deviceId
      ? { deviceId: { exact: deviceId }, ...quality }
      : { facingMode: facing, ...quality };
    navigator.mediaDevices
      .getUserMedia({ video, audio: false })
      .then((stream) => {
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          void videoRef.current.play().catch(() => undefined);
        }
        setActiveId(stream.getVideoTracks()[0]?.getSettings().deviceId ?? deviceId ?? null);
        setStatus("ready");
        // Device labels are only populated once permission is granted. Some
        // Androids surface the full multi-lens list (camera2 0/1/2/…) a beat
        // late, so enumerate now AND again shortly after.
        const enumerate = () =>
          navigator.mediaDevices
            .enumerateDevices()
            .then((all) => {
              if (cancelled) return;
              setDevices(
                all
                  .filter((d) => d.kind === "videoinput" && d.deviceId)
                  .map((d, i) => ({ id: d.deviceId, label: d.label || `Camera ${i + 1}` })),
              );
            })
            .catch(() => undefined);
        enumerate();
        const lateEnum = setTimeout(enumerate, 1200);
        navigator.mediaDevices.addEventListener?.("devicechange", enumerate);
        cleanupEnum.current = () => {
          clearTimeout(lateEnum);
          navigator.mediaDevices.removeEventListener?.("devicechange", enumerate);
        };
      })
      .catch((err) => {
        if (cancelled) return;
        setStatus(err?.name === "NotAllowedError" ? "denied" : "unavailable");
      });
    return () => {
      cancelled = true;
      cleanupEnum.current();
      streamRef.current?.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    };
  }, [facing, deviceId, attempt]);

  // Black-preview watchdog: on some phones getUserMedia succeeds while the OS
  // hasn't finished releasing the camera (e.g. right after the permission
  // probe), so the track never delivers frames and the preview stays black
  // until a manual refresh. If no frames have arrived shortly after "ready",
  // drop the stream and re-acquire — the refresh, automated. Capped retries.
  useEffect(() => {
    if (status !== "ready") return;
    const id = setTimeout(() => {
      const el = videoRef.current;
      const track = streamRef.current?.getVideoTracks()[0];
      const dead =
        !el || el.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !track || track.muted || track.readyState === "ended";
      if (dead) setAttempt((a) => (a < 3 ? a + 1 : a));
    }, 2500);
    return () => clearTimeout(id);
  }, [status, attempt]);

  // The confirm/review screens unmount the <video>; on remount the fresh
  // element has no srcObject and shows black. Re-attach the live stream after
  // every render where they've drifted apart.
  useEffect(() => {
    const el = videoRef.current;
    if (el && streamRef.current && el.srcObject !== streamRef.current) {
      el.srcObject = streamRef.current;
      void el.play().catch(() => undefined);
    }
    // iOS Safari paints the stream letterboxed against a stale intrinsic size
    // when frames start or the track resolution changes (WebKit 229792) — the
    // feed shows as a small band with the frame background around it. Nudging
    // object-fit forces the paint to recompute. Bound once per element; the
    // listeners die with it.
    if (el && !el.dataset.paintFix) {
      el.dataset.paintFix = "1";
      const nudge = () => {
        el.style.objectFit = "none";
        requestAnimationFrame(() => {
          el.style.objectFit = "cover";
        });
      };
      el.addEventListener("loadedmetadata", nudge);
      el.addEventListener("resize", nudge);
    }
  });

  const grab = useCallback(
    (maxSide?: number) => {
      if (!videoRef.current || status !== "ready") return Promise.reject(new Error("camera not ready"));
      return grabFrame(videoRef.current, maxSide);
    },
    [status],
  );

  // Pick a specific lens (primary / ultra-wide / macro / telephoto / front). Empty
  // string → clear the explicit pick and fall back to facingMode.
  const selectDevice = useCallback((id: string) => setDeviceId(id || null), []);

  return {
    videoRef,
    status,
    grab,
    devices,
    activeId: deviceId ?? activeId, // which lens is streaming now (drives the picker value)
    selectDevice,
  };
}
