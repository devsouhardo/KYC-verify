import type { ReactNode, RefObject } from "react";
import type { CameraDevice } from "../lib/camera";
import { useT } from "../lib/i18n";

interface CameraFrameProps {
  /** Aligned + locked: brackets + guide box snap to the verified green. */
  locked?: boolean;
  /** Real-time guidance, announced to screen readers. */
  guidance?: string;
  /** oval mask for selfie/liveness vs rectangle for documents. */
  shape?: "rect" | "oval";
  /** Draw the card-shaped alignment box (the doc aligner). Defaults on for rect. */
  guideBox?: boolean;
  /** Live camera element ref — when set, a <video> preview renders in the view. */
  videoRef?: RefObject<HTMLVideoElement | null>;
  /** Mirror the preview (selfie/front camera reads more naturally mirrored). */
  mirror?: boolean;
  /** Control rendered in the top-right corner (e.g. a switch-camera button). */
  action?: ReactNode;
  children?: ReactNode;
}

/** The capture window: rounded view + 4 L-brackets + card guide box + live guidance.
    State is never colour-only — guidance text + brackets both signal. */
export function CameraFrame({
  locked = false,
  guidance,
  shape = "rect",
  guideBox,
  videoRef,
  mirror = false,
  action,
  children,
}: CameraFrameProps) {
  const showGuide = guideBox ?? shape === "rect";
  return (
    <div className={["camframe", `camframe--${shape}`, locked ? "camframe--locked" : ""].filter(Boolean).join(" ")}>
      <div className="camframe__view">
        {videoRef ? (
          <video
            ref={videoRef}
            className="camframe__video"
            playsInline
            muted
            autoPlay
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              transform: mirror ? "scaleX(-1)" : undefined,
            }}
          />
        ) : null}
        {children}
      </div>
      {showGuide ? <span className="camframe__guidebox" aria-hidden="true" /> : null}
      {shape === "oval" ? <span className="camframe__ovalguide" aria-hidden="true" /> : null}
      <span className="camframe__bracket camframe__bracket--tl" aria-hidden="true" />
      <span className="camframe__bracket camframe__bracket--tr" aria-hidden="true" />
      <span className="camframe__bracket camframe__bracket--bl" aria-hidden="true" />
      <span className="camframe__bracket camframe__bracket--br" aria-hidden="true" />
      {action ? <div className="camframe__action">{action}</div> : null}
      {guidance ? (
        <p className="camframe__guidance" role="status" aria-live="polite">
          {guidance}
        </p>
      ) : null}
    </div>
  );
}

type Facing = "back" | "front" | "other";

/** Raw getUserMedia label ("camera2 2, facing back") → facing + lens kind. */
function classifyLens(label: string): { facing: Facing; kind: string } {
  const l = label.toLowerCase();
  const facing: Facing =
    l.includes("front") || l.includes("user") ? "front"
    : l.includes("back") || l.includes("rear") || l.includes("environment") ? "back"
    : "other";
  const kind =
    l.includes("ultra") ? "ultra-wide"
    : l.includes("wide") ? "wide"
    : l.includes("tele") || l.includes("zoom") ? "telephoto"
    : l.includes("macro") ? "macro"
    : l.includes("depth") ? "depth"
    : "";
  return { facing, kind };
}

/** Native lens picker — lists EVERY camera the device exposes, grouped by facing
    (a Pixel 7 Pro shows three Back lenses + one Front; multi-front phones show
    each front lens too). The OS-primary lens streams by default; picking any
    entry overrides it. Hidden when the device has only one camera. */
export function CameraSelect({
  devices,
  activeId,
  onSelect,
}: {
  devices: CameraDevice[];
  activeId: string | null;
  onSelect: (id: string) => void;
}) {
  const t = useT();
  if (devices.length < 2) return null;

  const groups: Record<Facing, { id: string; name: string }[]> = { back: [], front: [], other: [] };
  devices.forEach((d, i) => {
    const { facing, kind } = classifyLens(d.label);
    const base = kind || (facing !== "other" ? "camera" : d.label || t("camera.numbered", { n: i + 1 }));
    groups[facing].push({ id: d.id, name: base });
  });
  // Number duplicates within a group ("camera", "camera 2", …) so every lens is pickable.
  (Object.keys(groups) as Facing[]).forEach((f) => {
    const seen: Record<string, number> = {};
    groups[f] = groups[f].map((d) => {
      seen[d.name] = (seen[d.name] ?? 0) + 1;
      return seen[d.name] > 1 ? { ...d, name: `${d.name} ${seen[d.name]}` } : d;
    });
  });
  const GROUP_LABEL: Record<Facing, string> = { back: t("camera.back"), front: t("camera.front"), other: t("camera.other") };

  return (
    <select
      className="camframe__select"
      aria-label={t("camera.choose")}
      value={activeId ?? ""}
      onChange={(e) => onSelect(e.target.value)}
    >
      {(["back", "front", "other"] as Facing[]).map((f) =>
        groups[f].length ? (
          <optgroup key={f} label={GROUP_LABEL[f]}>
            {groups[f].map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </optgroup>
        ) : null,
      )}
    </select>
  );
}
