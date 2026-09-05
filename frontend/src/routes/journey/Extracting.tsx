import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { api } from "../../lib/api";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import { retakeCopy } from "../../lib/retake-copy";
import { ProcessingScreen } from "./Processing";

/** Runs the extraction ladder for the uploaded document sides. This is the one
    step where the server can send the applicant back a step, so failure copy
    travels with the redirect instead of being invented at the capture screen. */
export function Extracting() {
  const navigate = useNavigate();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const running = useRef(false);
  const t = useT();

  useEffect(() => {
    if (running.current) return;
    running.current = true;
    setFailed(false);
    api
      .extract()
      .then((res) => {
        if (res.status === "face_pending") {
          journey.fields = res.fields;
          journey.portrait = res.portrait ?? null;
          navigate("/confirm", { replace: true });
          return;
        }
        if (res.status === "review") {
          navigate("/result?status=review", { replace: true });
          return;
        }
        // Back to capture with the retry budget spent on the last attempt.
        journey.captured = [];
        navigate("/capture", { replace: true, state: { message: retakeCopy(res) } });
      })
      .catch(() => setFailed(true))
      .finally(() => {
        running.current = false;
      });
  }, [attempt, navigate]);

  if (failed) {
    return (
      <div className="page page--center">
        <EmptyState
          icon="linkOff"
          title={t("common.cantReach")}
          body={t("extracting.failBody")}
          action={<Button onClick={() => setAttempt((a) => a + 1)}>{t("common.tryAgain")}</Button>}
        />
      </div>
    );
  }

  return (
    <ProcessingScreen
      title={t("extracting.title")}
      labels={[t("extracting.label1"), t("extracting.label2"), t("extracting.label3")]}
      step={0}
      closable={journey.bootstrap?.notify_opt_in ?? false}
      visual={
        journey.docPreview ? (
          <div className="scanCard" aria-hidden="true">
            <img src={journey.docPreview} alt="" />
            <span className="scanCard__line" />
          </div>
        ) : undefined
      }
    />
  );
}
