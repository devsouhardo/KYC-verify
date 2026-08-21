import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { api } from "../../lib/api";
import { journey } from "../../lib/journey";
import { ProcessingScreen } from "./Processing";

const LABELS = ["Reading your ID", "Checking the details", "Almost there"];

const RETAKE_COPY: Record<string, string> = {
  wrong_document: "That doesn't look like the ID you chose. Photograph the document you selected.",
  unreadable: "We couldn't read your ID. Try again in better light, with less glare.",
};

/** Runs the extraction ladder for the uploaded document sides. This is the one
    step where the server can send the applicant back a step, so failure copy
    travels with the redirect instead of being invented at the capture screen. */
export function Extracting() {
  const navigate = useNavigate();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const running = useRef(false);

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
        navigate("/capture", { replace: true, state: { message: RETAKE_COPY[res.reason] ?? RETAKE_COPY.unreadable } });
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
          title="Can't reach verification"
          body="Connection lost while we read your ID. Your photos are saved — check your connection and try again."
          action={<Button onClick={() => setAttempt((a) => a + 1)}>Try again</Button>}
        />
      </div>
    );
  }

  return (
    <ProcessingScreen
      title="Reading your ID…"
      labels={LABELS}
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
