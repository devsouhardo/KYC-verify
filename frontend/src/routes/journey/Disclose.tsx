import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import { fieldLabel } from "../../lib/format";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./Disclose.module.css";

/** Fast pass (G6.5): the applicant already holds a verified credential, so the
    only thing left to decide is what this company is told about them.

    Everything starts ticked. The credential's whole point is being reusable,
    and a screen that starts empty reads as a chore rather than a choice; a
    holder who wants to withhold something has to be able to, not be made to
    opt in to their own verification. Sharing nothing is allowed and means
    something real: the company still learns a previously verified person is
    on the other end.

    The biometric comparison gets its own block rather than a line in the claims
    list, because it is a different consent about a different kind of data and
    the claims choice cannot stand in for it (G6.T5). It is stated plainly and
    not offered as a toggle: a fast pass *is* that comparison, and a switch that
    cannot be turned off is worse than a sentence that says so. */
export function Disclose() {
  const navigate = useNavigate();
  const offered = journey.bootstrap?.disclosure ?? [];
  const [chosen, setChosen] = useState<string[]>(offered);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const t = useT();

  function toggle(claim: string) {
    setChosen((prev) => (prev.includes(claim) ? prev.filter((c) => c !== claim) : [...prev, claim]));
  }

  async function share() {
    setBusy(true);
    setError(false);
    try {
      await api.disclose(chosen);
      navigate("/permission");
    } catch {
      setError(true);
      setBusy(false);
    }
  }

  const withheld = offered.length - chosen.length;

  return (
    <JourneyShell
      footer={
        <div className="stack-sm">
          <Button block loading={busy} onClick={share}>
            {chosen.length > 0 ? t("disclose.shareContinue") : t("disclose.continueWithout")}
          </Button>
          {withheld > 0 ? (
            <p className={`t-small ${s.withheld}`}>
              {withheld === 1 ? t("disclose.withheldOne") : t("disclose.withheldMany", { n: withheld })}
            </p>
          ) : null}
        </div>
      }
    >
      <div className="stack-lg">
        <div>
          <h1 className="t-display-lg">{t("disclose.title")}</h1>
          <p className={`t-body-lg ${s.lede}`}>{t("disclose.lede")}</p>
        </div>

        <Card tone="sage">
          <ul className={s.claims}>
            {offered.map((claim) => {
              const on = chosen.includes(claim);
              return (
                <li key={claim}>
                  <label className={s.claim}>
                    <span className={s.claimText}>
                      <span className="t-body-strong">{fieldLabel(claim)}</span>
                      <span className={`t-small ${s.claimNote}`}>
                        {on ? t("disclose.shared") : t("disclose.kept")}
                      </span>
                    </span>
                    <span className={s.control}>
                      <input
                        type="checkbox"
                        className={s.input}
                        checked={on}
                        onChange={() => toggle(claim)}
                      />
                      <span className={s.track} aria-hidden="true">
                        <span className={s.knob} />
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        </Card>

        <Card>
          <p className={`t-caption ${s.heading}`}>{t("disclose.selfieHeading")}</p>
          <p className="t-body">{t("disclose.selfieBody")}</p>
          <p className={`t-small ${s.match}`}>{t("disclose.selfieNote")}</p>
        </Card>

        <p className={`t-small ${s.note}`}>
          <Icon name="lock" size={16} aria-hidden="true" />
          {t("disclose.leaveOff")}
        </p>

        {error ? (
          <p className={`t-small ${s.note}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            {t("disclose.error")}
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
