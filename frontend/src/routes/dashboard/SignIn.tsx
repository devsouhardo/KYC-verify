import { useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { Logo } from "../../components/Logo";
import { signIn } from "../../lib/auth";
import s from "./SignIn.module.css";

/** Dashboard sign-in. Nothing here decides access — the API verifies the token
    and reads the customer claim from it; this screen only obtains one. */
export function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const message = await signIn(email.trim(), password);
    // On success the auth store notifies and the gate swaps this screen out,
    // so there is nothing to navigate to here.
    if (message) {
      setError(message);
      setBusy(false);
    }
  }

  return (
    <main className={s.page}>
      <Card className={s.card}>
        <div className={s.head}>
          <Logo />
          <h1 className={`t-h1 ${s.title}`}>Sign in</h1>
          <p className={`t-body ${s.lede}`}>Use the account your administrator set up for you.</p>
        </div>

        <form onSubmit={submit} className={s.form}>
          <div className="field">
            <label className="field__label" htmlFor="si-email">
              Email
            </label>
            <input
              id="si-email"
              className="field__input"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="field">
            <label className="field__label" htmlFor="si-password">
              Password
            </label>
            <input
              id="si-password"
              className="field__input"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          {error ? (
            <p className={`t-small ${s.error}`} role="alert">
              <Icon name="alert" size={16} aria-hidden="true" />
              <span>{error}</span>
            </p>
          ) : null}

          <Button type="submit" block loading={busy} disabled={!email || !password}>
            Sign in
          </Button>
        </form>

        <p className={`t-caption ${s.foot}`}>
          <Icon name="lock" size={12} aria-hidden="true" /> Sessions expire automatically. Ask your
          administrator for access.
        </p>
      </Card>

      <Link className={`t-small ${s.back}`} to="/">
        Back to Veritas
      </Link>
    </main>
  );
}
