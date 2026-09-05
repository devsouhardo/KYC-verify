import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon, type IconName } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { useIsDesktop } from "../../lib/device";
import { useT } from "../../lib/i18n";
import s from "./Welcome.module.css";

export function Welcome() {
  const navigate = useNavigate();
  const isDesktop = useIsDesktop();
  const t = useT();
  const STEPS = [
    { n: "1", title: t("welcome.step1Title"), body: t("welcome.step1Body") },
    { n: "2", title: t("welcome.step2Title"), body: t("welcome.step2Body") },
    { n: "3", title: t("welcome.step3Title"), body: t("welcome.step3Body") },
  ];
  const NEED: { icon: IconName; label: string }[] = [
    { icon: "id", label: t("welcome.needId") },
    { icon: "sun", label: t("welcome.needLight") },
    { icon: "clock", label: t("welcome.needTime") },
  ];
  // Desktop has no good rear camera — hand the flow off to a phone via QR.
  useEffect(() => {
    if (isDesktop) navigate("/continue", { replace: true });
  }, [isDesktop, navigate]);
  if (isDesktop) return null;

  return (
    <JourneyShell
      footer={
        <Button block onClick={() => navigate("/consent")}>
          {t("common.start")}
        </Button>
      }
    >
      <div className="welcome">
        <p className="welcome__eyebrow t-caption">{t("welcome.eyebrow")}</p>
        <h1 className={`t-display-hero ${s.hero}`}>{t("welcome.title")}</h1>
        <p className="t-body-lg welcome__lede">{t("welcome.lede")}</p>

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
          <p className={`t-small ${s.needLabel}`}>{t("welcome.needLabel")}</p>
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
