import { Link } from "react-router-dom";
import { Icon, type IconName } from "../../components/Icon";
import { Logo } from "../../components/Logo";
import s from "./Landing.module.css";

const STEPS: { icon: IconName; title: string; body: string }[] = [
  { icon: "id", title: "Photograph the ID", body: "Auto-capture squares the card and reads it — NID, passport or licence." },
  { icon: "selfie", title: "Take a selfie", body: "One short burst confirms a live person, and that they match the ID." },
  { icon: "shieldCheck", title: "Get a decision", body: "Approve, decline or route to a human — with a webhook either way." },
];

/** Product root. The applicant journey lives under /s/<token>; anyone arriving
    here without a link is a customer, so this page points them at the dashboard. */
export function Landing() {
  return (
    <main className={s.page}>
      <header className={s.bar}>
        <Logo />
        <Link className="btn btn--secondary" to="/dashboard">
          Sign in to dashboard
        </Link>
      </header>

      <section className={s.hero}>
        <p className={`t-caption ${s.eyebrow}`}>Identity verification</p>
        <h1 className={`t-display-hero ${s.title}`}>Identity verification for Bangladesh-first products</h1>
        <p className={`t-body-lg ${s.lede}`}>
          Send your customer a link. They photograph their ID and take a selfie. You get a decision
          and a webhook, usually in under two minutes.
        </p>
        <div className={s.actions}>
          <Link className="btn btn--primary" to="/dashboard/create">
            Create a verification link
          </Link>
          <Link className="btn btn--tertiary" to="/dashboard">
            Open the dashboard
          </Link>
        </div>
      </section>

      <section className={s.how} aria-labelledby="how-heading">
        <h2 id="how-heading" className={`t-h2 ${s.howTitle}`}>
          How it works
        </h2>
        <ol className={`${s.steps} stagger`}>
          {STEPS.map((step, i) => (
            <li key={step.title} className={s.step}>
              <span className={s.stepNum} aria-hidden="true">
                {i + 1}
              </span>
              <span className="icon-chip" aria-hidden="true">
                <Icon name={step.icon} size={24} />
              </span>
              <span className={`t-body-strong ${s.stepTitle}`}>{step.title}</span>
              <span className={`t-small ${s.stepBody}`}>{step.body}</span>
            </li>
          ))}
        </ol>
      </section>

      <footer className={s.foot}>
        <p className="t-caption">
          <Icon name="lock" size={12} /> Evidence is encrypted, access-logged, and erasable on request.
        </p>
      </footer>
    </main>
  );
}
