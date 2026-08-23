import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { CameraFrame, CameraSelect } from "../../components/CameraFrame";
import { Icon, type IconName } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api, isApiError, toJpeg, type ChallengePrompt, type FaceResult } from "../../lib/api";
import { isBlackFrame, useCamera, videoLuminance } from "../../lib/camera";
import { journey } from "../../lib/journey";
import { ProcessingScreen } from "./Processing";
import s from "./Selfie.module.css";

const STEPS = [
  { id: "document", label: "Document" },
  { id: "selfie", label: "Selfie" },
  { id: "result", label: "Result" },
];

// Burst shape: ~6 frames over ~1.5 s gives the face service enough motion to
// read passive liveness without making the applicant hold a pose. Every frame
// costs a detect+PAD+embed server-side, so fewer frames = faster verdicts.
const BURST_FRAMES = 6;
const BURST_INTERVAL_MS = 250;
// Challenge burst: long enough for a brief turn-and-back.
const CHALLENGE_FRAMES = 10;
const CHALLENGE_INTERVAL_MS = 200;
/** Beat between showing the prompt and recording, so the turn lands on film. */
const CHALLENGE_LEAD_MS = 900;
/** Frames the upload fallback sends when there's no camera to burst from. */
const FALLBACK_FRAMES = 3;

const TIPS: { icon: IconName; text: string }[] = [
  { icon: "sun", text: "Good light" },
  { icon: "face", text: "Face the camera" },
  { icon: "eye", text: "No sunglasses or hats" },
];

const PROMPTS: Record<ChallengePrompt, string> = {
  turn_left: "Turn your head to the LEFT",
  turn_right: "Turn your head to the RIGHT",
};

/** The wait after the burst is real compute (~5-10s): narrate what the system
    is genuinely doing so the time reads as diligence, not lag. */
const CHECKING_MSGS = [
  "Matching your face with the photo on your ID…",
  "Making sure it's a live person, not a photo or a screen…",
  "Double-checking the details…",
  "Almost there…",
];

/** Corrective guidance when the previous challenge burst didn't pass. */
function guidanceFor(res: Extract<FaceResult, { status: "challenge" }>): string | null {
  const dir = res.prompt === "turn_left" ? "left" : "right";
  switch (res.reason) {
    case "wrong_direction":
      return `You turned ${res.observed} but we asked for ${res.expected}. This time turn ${dir}.`;
    case "no_turn":
      return `We didn't see your head turn. Turn clearly to the ${dir}, then look back at the camera.`;
    case "no_face":
      return "We couldn't see your face. Keep it inside the circle in good light.";
    case "multiple_faces":
      return "Make sure only you are in the frame.";
    default:
      // "fast_pass_risk" lands here on purpose. There was no previous burst to
      // give guidance about, and telling an applicant we think their attempt
      // looks off is both system vocabulary and a hint to whoever is probing.
      return null;
  }
}

type Phase = "intro" | "burst" | "challenge" | "checking";

/** Selfie + liveness (UX flow S6/S7). A hold-still burst feeds the face match
    and passive liveness; the server then always demands one randomized head-turn
    challenge, recorded as a second burst and verified against the prompt. A
    wrong or missing turn comes back with corrective guidance and a fresh
    prompt, up to the attempt cap. */
export function Selfie() {
  const navigate = useNavigate();
  const { videoRef, status: cam, grab, devices, activeId, selectDevice } = useCamera("user");
  const [phase, setPhase] = useState<Phase>("intro");
  // Turn recorded: pairs the "done" buzz/tone with a big visual check for
  // when the eyes come back to the screen. Text alone doesn't land here.
  const [turnCaptured, setTurnCaptured] = useState(false);
  const [challenge, setChallenge] = useState<ChallengePrompt | null>(null);
  const [guide, setGuide] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = useRef(false);
  // Frames already uploaded this session: challenge bursts append after the
  // hold-still burst so the server sees one ordered sequence (straight → turn).
  const framesSent = useRef(0);

  const noCamera = cam === "denied" || cam === "unavailable";

  // Cues that land while the applicant's eyes are OFF the screen (mid head
  // turn): vibration (Android; iOS Safari has no vibrate API) and two short
  // tones. The AudioContext unlocks on the Start tap — a user gesture.
  const audioCtx = useRef<AudioContext | null>(null);
  function unlockAudio() {
    try {
      audioCtx.current ??= new AudioContext();
      void audioCtx.current.resume();
    } catch {
      /* no audio available — vibration and visuals still cue */
    }
  }
  function cue(kind: "start" | "done") {
    navigator.vibrate?.(kind === "start" ? 80 : [60, 60, 60]);
    const ctx = audioCtx.current;
    if (!ctx) return;
    try {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = kind === "start" ? 440 : 660;
      gain.gain.value = 0.08;
      osc.connect(gain).connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + (kind === "start" ? 0.15 : 0.25));
    } catch {
      /* cue is best-effort */
    }
  }

  // Progressive checking copy: step through CHECKING_MSGS while the face
  // service scores the burst, holding on the last one.
  const [checkStep, setCheckStep] = useState(0);
  useEffect(() => {
    if (phase !== "checking") {
      setCheckStep(0);
      return;
    }
    const id = setInterval(() => setCheckStep((i) => Math.min(i + 1, CHECKING_MSGS.length - 1)), 2600);
    return () => clearInterval(id);
  }, [phase]);

  // Pre-flight lighting check: warn about a dark room BEFORE the burst runs
  // into no-face retries. Advisory only — Start stays enabled.
  const [lowLight, setLowLight] = useState(false);
  useEffect(() => {
    if (phase !== "intro" || cam !== "ready") {
      setLowLight(false);
      return;
    }
    const id = setInterval(() => {
      const v = videoRef.current;
      const lum = v ? videoLuminance(v) : null;
      if (lum !== null) setLowLight(lum < 35);
    }, 1000);
    return () => clearInterval(id);
  }, [phase, cam, videoRef]);

  const finish = useCallback(
    async () => {
      setPhase("checking");
      try {
        const res = await api.face(framesSent.current);
        if (res.status === "challenge") {
          setChallenge(res.prompt);
          setGuide(guidanceFor(res));
          setPhase("challenge");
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
  // A challenge burst is the same loop, longer and after a get-ready beat.
  useEffect(() => {
    if (phase === "burst" || phase === "challenge") setTurnCaptured(false);
    if ((phase !== "burst" && phase !== "challenge") || cam !== "ready" || running.current) return;
    running.current = true;
    let cancelled = false;
    const frames = phase === "challenge" ? CHALLENGE_FRAMES : BURST_FRAMES;
    const interval = phase === "challenge" ? CHALLENGE_INTERVAL_MS : BURST_INTERVAL_MS;
    const uploads: Promise<void>[] = [];

    (async () => {
      try {
        if (phase === "challenge") {
          cue("start"); // buzz/tone: the turn starts now
          await new Promise((r) => setTimeout(r, CHALLENGE_LEAD_MS));
        }
        const base = framesSent.current;
        for (let i = 0; i < frames; i++) {
          if (cancelled) return;
          let shot = await grab(800);
          // Camera warm-up hands back all-black frames (every session's frame
          // 0 was pure black in evidence). Re-grab briefly instead of
          // uploading a frame the face service can do nothing with.
          for (let retry = 0; retry < 3 && (await isBlackFrame(shot.blob)); retry++) {
            await new Promise((r) => setTimeout(r, 150));
            shot = await grab(800);
          }
          uploads.push(api.upload("selfie", shot.blob, { frame: base + i }));
          await new Promise((r) => setTimeout(r, interval));
        }
        framesSent.current = base + frames;
        // Recording is over — the double buzz/higher tone says "look back at
        // the screen" without needing eyes on it; the big check confirms it
        // visually the moment they do.
        if (phase === "challenge" && !cancelled) {
          cue("done");
          setTurnCaptured(true);
        }
        await Promise.all(uploads);
        if (!cancelled) await finish();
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
      consistent frame set. It cannot answer a turn challenge, so the server
      exhausts the attempts and routes to human review rather than approving. */
  async function onFilePicked(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setPhase("checking");
    setError(null);
    try {
      const jpeg = await toJpeg(file, 800);
      const base = framesSent.current;
      await Promise.all(
        Array.from({ length: FALLBACK_FRAMES }, (_, i) => api.upload("selfie", jpeg, { frame: base + i })),
      );
      framesSent.current = base + FALLBACK_FRAMES;
      await finish();
    } catch {
      setError("That photo couldn't be uploaded. Try again.");
      setPhase("intro");
    }
  }

  // Camera-less "checking" has nothing live to show; everyone else keeps the
  // camera on screen through the whole check — it never goes dark mid-flow.
  if (phase === "checking" && noCamera) {
    return (
      <ProcessingScreen
        title="Checking it's really you…"
        labels={["Matching your face to your ID", "Checking for a live person", "Almost there"]}
        step={1}
      />
    );
  }

  if (phase === "burst" || phase === "challenge" || phase === "checking") {
    const checking = phase === "checking";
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
            <h1 className="t-display-lg">
              {checking ? "Checking…" : challenge ? PROMPTS[challenge] : "Hold still…"}
            </h1>
            <p className="t-body" role={guide ? "alert" : undefined} aria-live={checking ? "polite" : undefined}>
              {checking
                ? CHECKING_MSGS[checkStep]
                : (guide ??
                  (challenge
                    ? "A brief turn is enough — your eyes don't need to stay on the screen. You'll feel a buzz (or hear a tone) when it's captured, then look back."
                    : "Keep your face inside the circle for a couple of seconds."))}
            </p>
          </div>
          {checking && journey.portrait ? (
            <div className={s.compareStrip}>
              <img className={s.compareId} src={journey.portrait} alt="The photo on your ID" />
              <span className={s.compareDots} aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
              <span className={s.compareCam} aria-hidden="true">
                <Icon name="face" size={26} />
              </span>
              <span className="t-small">Comparing with your ID photo</span>
            </div>
          ) : null}
          {!noCamera ? (
            <div className={s.cam}>
              <CameraFrame
                shape="oval"
                videoRef={videoRef}
                mirror
                locked
                guidance={
                  checking
                    ? "Checking…"
                    : cam !== "ready"
                      ? "Starting camera…"
                      : challenge
                        ? challenge === "turn_left"
                          ? "Turn left"
                          : "Turn right"
                        : "Recording…"
                }
              >
                {/* Turn recorded: full-frame check, visible the instant the
                    eyes come back. */}
                {turnCaptured ? (
                  <span className={s.gotIt} aria-hidden="true">
                    <Icon name="check" size={44} />
                  </span>
                ) : null}
                {/* Variant D turn cue: half-frame lime wash + big chevron on the
                    turn side. Mirrored preview, so no direction flip needed. */}
                {challenge && !checking && !turnCaptured ? (
                  <div
                    className={`${s.turnCue} ${challenge === "turn_right" ? s["turnCue--right"] : ""}`}
                    aria-hidden="true"
                  >
                    <span className={s.turnWash} />
                    <svg className={s.turnArrow} width="30" height="44" viewBox="0 0 30 44">
                      <path d="M24 4 L8 22 L24 40" strokeWidth="7" fill="none" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </div>
                ) : null}
              </CameraFrame>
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
      <Button
        block
        disabled={cam !== "ready"}
        onClick={() => {
          unlockAudio();
          setPhase("burst");
        }}
      >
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
              guidance={error ?? (lowLight ? "Quite dark — find more light" : "Keep your face inside the circle")}
              action={<CameraSelect devices={devices} activeId={activeId} onSelect={selectDevice} />}
            />
          </div>
        </div>
      )}
    </JourneyShell>
  );
}
