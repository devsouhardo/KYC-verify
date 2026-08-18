import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import s from "./CameraPermission.module.css";

type Phase = "primer" | "requesting" | "blocked";

export function CameraPermission() {
  const navigate = useNavigate();
  const [phase, setPhase] = useState<Phase>("primer");
  const [errName, setErrName] = useState<string | null>(null);

  // Real browser request. Grant → continue; deny / no camera / insecure
  // context (getUserMedia missing) → the blocked recovery state, which always
  // offers the upload fallback so the user is never stuck.
  async function requestCamera() {
    const media = navigator.mediaDevices;
    if (!media?.getUserMedia) {
      setPhase("blocked");
      return;
    }
    setPhase("requesting");
    try {
      const stream = await media.getUserMedia({ video: true });
      stream.getTracks().forEach((t) => t.stop()); // nothing is recorded yet
      navigate("/document");
    } catch (e) {
      // Surfaced in the blocked view: "NotAllowedError" with permission
      // granted almost always means an in-app browser, not the user's fault.
      setErrName((e as Error)?.name ?? "unknown");
      setPhase("blocked");
    }
  }

  const uploadInstead = (
    <Button block variant="tertiary" onClick={() => navigate("/document")}>
      Upload a photo instead
    </Button>
  );

  let footer;
  if (phase === "requesting") {
    footer = (
      <div className="stack-sm">
        <Button block loading disabled>
          Waiting for permission…
        </Button>
        {uploadInstead}
      </div>
    );
  } else {
    footer = (
      <div className="stack-sm">
        <Button block onClick={requestCamera}>
          {phase === "blocked" ? "Try again" : "Allow camera"}
        </Button>
        {uploadInstead}
      </div>
    );
  }

  return (
    <JourneyShell onBack={() => navigate("/consent")} footer={footer}>
      {phase === "requesting" ? (
        <div className={s.waiting}>
          <ProcessingIndicator label="Waiting for permission…" />
          <p className="t-body">Choose “Allow” in your browser to continue.</p>
        </div>
      ) : phase === "blocked" ? (
        <div className="stack-lg">
          <div>
            <h1 className={`t-display-lg ${s.title}`}>Camera access was blocked</h1>
            <p className={`t-body-lg ${s.lede}`}>
              No problem — switch it back on below, or just upload a photo instead.
            </p>
          </div>

          <Card tone="sage">
            <div className={s.reason} role="alert">
              <span className="icon-chip icon-chip--warning icon-chip--sm">
                <Icon name="cameraOff" size={20} />
              </span>
              <p className="t-body">Your browser is blocking the camera for this page.</p>
            </div>
            <ol className={`steplist ${s.steps} stagger`}>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  1
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>
                  Tap the lock or camera icon in your browser&apos;s address bar.
                </span>
              </li>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  2
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>
                  Allow camera access for this page.
                </span>
              </li>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  3
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>
                  Come back and tap “Try again”.
                </span>
              </li>
            </ol>
            <p className="t-small">
              Opened this link inside another app (WhatsApp, Facebook, Instagram)? Its built-in
              browser often blocks the camera even when permission is allowed — use the app&apos;s
              menu to open this page in Chrome or Safari instead.
            </p>
            {errName ? <p className="t-caption">Technical detail: {errName}</p> : null}
          </Card>
        </div>
      ) : (
        <div className="stack-lg">
          <span className="motif-hero" aria-hidden="true">
            <Icon name="camera" size={38} />
          </span>
          <div className={s.intro}>
            <h1 className={`t-display-lg ${s.title}`}>Turn on your camera</h1>
            <p className={`t-body-lg ${s.lede}`}>
              We use your camera to photograph your ID and take a quick selfie. Nothing is recorded
              until you&apos;re ready.
            </p>
          </div>

          <ul className={`${s.uses} stagger`}>
            <li className={s.use}>
              <span className="icon-chip">
                <Icon name="id" size={22} />
              </span>
              <span className="t-body">Photograph your ID</span>
            </li>
            <li className={s.use}>
              <span className="icon-chip">
                <Icon name="selfie" size={22} />
              </span>
              <span className="t-body">Take a quick selfie</span>
            </li>
          </ul>
        </div>
      )}
    </JourneyShell>
  );
}
