import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { CameraFrame, CameraSelect } from "../../components/CameraFrame";
import { Icon, type IconName } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api, isApiError, toJpeg, type ChallengePrompt } from "../../lib/api";
import { useCamera } from "../../lib/camera";
import { journey } from "../../lib/journey";
import { ProcessingScreen } from "./Processing";
import s from "./Selfie.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

// Burst shape: ~8 frames over ~2 s gives the face service enough motion to read
// passive liveness without making the applicant hold a pose.
const BURST_FRAMES = 8;
const BURST_INTERVAL_MS = 250;
/** Frames the upload fallback sends when there's no camera to burst from. */
const FALLBACK_FRAMES = 3;

const TIPS: { icon: IconName; text: string }[] = [
  { icon: "sun", text: "Good light" },
  { icon: "face", text: "Face the camera" },
  { icon: "eye", text: "No sunglasses or hats" },
];

const PROMPTS: Record<ChallengePrompt, string> = {
  blink_twice: "Blink twice",
  turn_left: "Turn your head to the left",
  turn_right: "Turn your head to the right",
};

type Phase = "intro" | "capturing" | "deciding";

/** Selfie + liveness (UX flow S6/S7). One burst answers both the match and the
    passive liveness check; a borderline liveness score comes back as a single
    randomized challenge, which is just another burst under a spoken prompt. */
export function Selfie() {
  const navigate = useNavigate();
  const { videoRef, status: cam, grab, devices, activeId, selectDevice } = useCamera("user");
  const [phase, setPhase] = useState<Phase>("intro");
  const [challenge, setChallenge] = useState<ChallengePrompt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = useRef(false);

  const noCamera = cam === "denied" || cam === "unavailable";

  const finish = useCallback(
    async (frameCount: number) => {
      setPhase("deciding");
      try {
        const res = await api.face(frameCount);
        if (res.status === "challenge") {
          setChallenge(res.prompt);
          setPhase("capturing");
          return;
        }
        if (res.redirect_url) journey.redirectUrl = res.redirect_url;
        navigate(`/result?status=${res.status}`, { replace: true });
      } catch (e) {
        // bad_state means the session already moved on (a second device, a
        // retry landing late). Re-bootstrap rather than guessing an outcome.
        if (isApiError(e) && e.code === "bad_state") {
          navigate("/", { replace: true });
          return;
        }
        setError("We couldn't finish the check. Check your connection and try again.");
        setPhase("intro");
      }
    },
    [navigate],
  );

  // The burst itself: grab frames on a fixed cadence and upload each as it is
  // taken, so the network cost overlaps the capture instead of following it.
  useEffect(() => {
    if (phase !== "capturing" || cam !== "ready" || running.current) return;
    running.current = true;
    let cancelled = false;
    const uploads: Promise<void>[] = [];

    (async () => {
      try {
        for (let i = 0; i < BURST_FRAMES; i++) {
          if (cancelled) return;
          const shot = await grab(800);
          uploads.push(api.upload("selfie", shot.blob, { frame: i }));
          await new Promise((r) => setTimeout(r, BURST_INTERVAL_MS));
        }
        await Promise.all(uploads);
        if (!cancelled) await finish(BURST_FRAMES);
      } catch {
        if (cancelled) return;
        setError("We couldn't capture your selfie. Try again.");
        setPhase("intro");
      } finally {
        running.current = false;
      }
    })();

    return () => {
      cancelled = true;
      running.current = false;
    };
  }, [phase, cam, grab, finish]);

  /** No usable camera: one uploaded photo, repeated so the face service has a
      consistent frame set. Passive liveness will score it low, which routes the
      session to human review rather than silently passing it. */
  async function onFilePicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setPhase("deciding");
    setError(null);
    try {
      const jpeg = await toJpeg(file, 800);
      await Promise.all(
        Array.from({ length: FALLBACK_FRAMES }, (_, i) => api.upload("selfie", jpeg, { frame: i })),
      );
      await finish(FALLBACK_FRAMES);
    } catch {
      setError("That photo couldn't be uploaded. Try again.");
      setPhase("intro");
    }
  }

  if (phase === "deciding") {
    return (
      <ProcessingScreen
        title="Checking it's really you…"
        labels={["Matching your face to your ID", "Checking for a live person", "Almost there"]}
        step={1}
      />
    );
  }

  if (phase === "capturing") {
    return (
      <JourneyShell
        steps={STEPS}
        current={1}
        // Without a camera the burst can't run, so the challenge has to be
        // answered with a fresh photo instead of leaving the applicant stuck.
        footer={
          noCamera ? (
            <Button block>
              <label className={s.uploadLabel}>
                Upload a new photo
                <input type="file" accept="image/*" hidden onChange={(e) => void onFilePicked(e)} />
              </label>
            </Button>
          ) : null
        }
      >
        <div className={s.layout}>
          <div className="stack-sm">
            <h1 className="t-display-lg">{challenge ? PROMPTS[challenge] : "Hold still…"}</h1>
            <p className="t-body">
              {challenge
                ? "One more check — follow the instruction above while we record."
                : "Keep your face inside the circle for a couple of seconds."}
            </p>
          </div>
          {!noCamera ? (
            <div className={s.cam}>
              <CameraFrame
                shape="oval"
                videoRef={videoRef}
                mirror
                locked
                guidance={cam === "ready" ? "Recording…" : "Starting camera…"}
              />
            </div>
          ) : null}
        </div>
      </JourneyShell>
    );
  }

  const footer = noCamera ? (
    <Button block>
      <label className={s.uploadLabel}>
        Upload a photo instead
        <input type="file" accept="image/*" hidden onChange={(e) => void onFilePicked(e)} />
      </label>
    </Button>
  ) : (
    <div className="stack-sm">
      <Button block disabled={cam !== "ready"} onClick={() => setPhase("capturing")}>
        {cam === "ready" ? (error ? "Try again" : "Start") : "Starting camera…"}
      </Button>
      <Button block variant="tertiary">
        <label className={s.uploadLabel}>
          Camera not working?
          <input type="file" accept="image/*" hidden onChange={(e) => void onFilePicked(e)} />
        </label>
      </Button>
    </div>
  );

  return (
    <JourneyShell steps={STEPS} current={1} footer={footer}>
      {noCamera ? (
        <div className="stack-md">
          <h1 className="t-display-lg">Now a quick selfie</h1>
          <Card tone="sage">
            <div className={s.fallback} role="status">
              <span className="icon-chip icon-chip--pale">
                <Icon name="cameraOff" size={22} />
              </span>
              <p className="t-body">
                We can&apos;t reach the camera on this device. Upload a clear photo of your face
                instead — a person may review your case.
              </p>
            </div>
          </Card>
        </div>
      ) : (
        <div className={s.layout}>
          <div className="stack-sm">
            <h1 className="t-display-lg">Now a quick selfie</h1>
            <p className="t-body">
              This confirms your ID is really yours. It takes about two seconds — just look straight
              at the camera.
            </p>
          </div>

          <ul className={`${s.tips} stagger`}>
            {TIPS.map((tip) => (
              <li key={tip.icon} className={s.tip}>
                <span className="icon-chip icon-chip--sm icon-chip--pale">
                  <Icon name={tip.icon} size={18} />
                </span>
                <span className="t-small">{tip.text}</span>
              </li>
            ))}
          </ul>

          <div className={s.cam}>
            <CameraFrame
              shape="oval"
              videoRef={videoRef}
              mirror
              guidance={error ?? "Keep your face inside the circle"}
              action={<CameraSelect devices={devices} activeId={activeId} onSelect={selectDevice} />}
            />
          </div>
        </div>
      )}
    </JourneyShell>
  );
}
