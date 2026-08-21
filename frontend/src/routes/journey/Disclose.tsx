import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { JourneyShell } from "../../components/JourneyShell";
import { api } from "../../lib/api";
import { fieldLabel } from "../../lib/format";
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
            {chosen.length > 0 ? "Share and continue" : "Continue without sharing"}
          </Button>
          {withheld > 0 ? (
            <p className={`t-small ${s.withheld}`}>
              {withheld === 1 ? "1 detail stays private." : `${withheld} details stay private.`}
            </p>
          ) : null}
        </div>
      }
    >
      <div className="stack-lg">
        <div>
          <h1 className="t-display-lg">Choose what to share</h1>
          <p className={`t-body-lg ${s.lede}`}>
            You already have a verified ID check. Pick what the business that sent you here gets to
            see, then take one selfie so we know it&apos;s you.
          </p>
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
                        {on ? "Shared with this business" : "Kept private"}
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
          <p className={`t-caption ${s.heading}`}>The selfie you are about to take</p>
          <p className="t-body">
            We will compare it with the face from the ID check you already passed, to be sure it
            is you. That comparison happens on our servers. The business that sent you here is
            told whether it matched, and nothing about where your earlier check was done.
          </p>
          <p className={`t-small ${s.match}`}>
            Continuing means you agree to that. It is the whole of this short check, so there is
            no way to skip it and carry on. You can leave instead.
          </p>
        </Card>

        <p className={`t-small ${s.note}`}>
          <Icon name="lock" size={16} aria-hidden="true" />
          Anything you leave off is never sent. Your ID photos are not shared either way.
        </p>

        {error ? (
          <p className={`t-small ${s.note}`} role="alert">
            <Icon name="alert" size={16} aria-hidden="true" />
            We couldn&apos;t save your choice. Check your connection and try again.
          </p>
        ) : null}
      </div>
    </JourneyShell>
  );
}
