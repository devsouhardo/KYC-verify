import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { ProcessingIndicator } from "../../components/ProcessingIndicator";
import { useT } from "../../lib/i18n";
import s from "./CameraPermission.module.css";

type Phase = "primer" | "requesting" | "blocked";

export function CameraPermission() {
  const navigate = useNavigate();
  const [phase, setPhase] = useState<Phase>("primer");
  const [errName, setErrName] = useState<string | null>(null);
  const t = useT();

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
      {t("common.uploadInstead")}
    </Button>
  );

  let footer;
  if (phase === "requesting") {
    footer = (
      <div className="stack-sm">
        <Button block loading disabled>
          {t("permission.waiting")}
        </Button>
        {uploadInstead}
      </div>
    );
  } else {
    footer = (
      <div className="stack-sm">
        <Button block onClick={requestCamera}>
          {phase === "blocked" ? t("common.tryAgain") : t("permission.allow")}
        </Button>
        {uploadInstead}
      </div>
    );
  }

  return (
    <JourneyShell onBack={() => navigate("/consent")} footer={footer}>
      {phase === "requesting" ? (
        <div className={s.waiting}>
          <ProcessingIndicator label={t("permission.waiting")} />
          <p className="t-body">{t("permission.chooseAllow")}</p>
        </div>
      ) : phase === "blocked" ? (
        <div className="stack-lg">
          <div>
            <h1 className={`t-display-lg ${s.title}`}>{t("permission.blockedTitle")}</h1>
            <p className={`t-body-lg ${s.lede}`}>{t("permission.blockedLede")}</p>
          </div>

          <Card tone="sage">
            <div className={s.reason} role="alert">
              <span className="icon-chip icon-chip--warning icon-chip--sm">
                <Icon name="cameraOff" size={20} />
              </span>
              <p className="t-body">{t("permission.blockedReason")}</p>
            </div>
            <ol className={`steplist ${s.steps} stagger`}>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  1
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>{t("permission.step1")}</span>
              </li>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  2
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>{t("permission.step2")}</span>
              </li>
              <li className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  3
                </span>
                <span className={`steplist__body t-body ${s.stepText}`}>{t("permission.step3")}</span>
              </li>
            </ol>
            <p className="t-small">{t("permission.inApp")}</p>
            {errName ? <p className="t-caption">{t("permission.technical", { name: errName })}</p> : null}
          </Card>
        </div>
      ) : (
        <div className="stack-lg">
          <span className="motif-hero" aria-hidden="true">
            <Icon name="camera" size={38} />
          </span>
          <div className={s.intro}>
            <h1 className={`t-display-lg ${s.title}`}>{t("permission.title")}</h1>
            <p className={`t-body-lg ${s.lede}`}>{t("permission.lede")}</p>
          </div>

          <ul className={`${s.uses} stagger`}>
            <li className={s.use}>
              <span className="icon-chip">
                <Icon name="id" size={22} />
              </span>
              <span className="t-body">{t("permission.usePhotograph")}</span>
            </li>
            <li className={s.use}>
              <span className="icon-chip">
                <Icon name="selfie" size={22} />
              </span>
              <span className="t-body">{t("permission.useSelfie")}</span>
            </li>
          </ul>
        </div>
      )}
    </JourneyShell>
  );
}
