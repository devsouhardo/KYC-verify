import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon, type IconName } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { useIsDesktop } from "../../lib/device";
import s from "./Welcome.module.css";

const STEPS = [
  { n: "1", title: "Photograph your ID", body: "Front (and back, if asked)." },
  { n: "2", title: "Take a quick selfie", body: "So we know it's really you." },
  { n: "3", title: "You're done", body: "We send the result back." },
];

const NEED: { icon: IconName; label: string }[] = [
  { icon: "id", label: "Your ID document" },
  { icon: "sun", label: "A well-lit spot" },
  { icon: "clock", label: "About 2 minutes" },
];

export function Welcome() {
  const navigate = useNavigate();
  const isDesktop = useIsDesktop();
  // Desktop has no good rear camera — hand the flow off to a phone via QR.
  useEffect(() => {
    if (isDesktop) navigate("/continue", { replace: true });
  }, [isDesktop, navigate]);
  if (isDesktop) return null;

  return (
    <JourneyShell
      footer={
        <Button block onClick={() => navigate("/consent")}>
          Start
        </Button>
      }
    >
      <div className="welcome">
        <p className="welcome__eyebrow t-caption">You've been asked to verify your identity</p>
        <h1 className={`t-display-hero ${s.hero}`}>Verify your identity</h1>
        <p className="t-body-lg welcome__lede">
          Confirm it's really you. It takes about 2 minutes and your details stay private.
        </p>

        <Card tone="sage" className="welcome__steps">
          <ol className="steplist stagger">
            {STEPS.map((step) => (
              <li key={step.n} className="steplist__item">
                <span className="steplist__num" aria-hidden="true">
                  {step.n}
                </span>
                <span>
                  <span className="t-body-strong steplist__title">{step.title}</span>
                  <span className="t-small steplist__body">{step.body}</span>
                </span>
              </li>
            ))}
          </ol>
        </Card>

        <div className={s.need}>
          <p className={`t-small ${s.needLabel}`}>You'll need</p>
          <ul className={s.needList}>
            {NEED.map((n) => (
              <li key={n.icon} className={s.needRow}>
                <span className="icon-chip" aria-hidden="true">
                  <Icon name={n.icon} size={22} />
                </span>
                <span className="t-body">{n.label}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </JourneyShell>
  );
}
