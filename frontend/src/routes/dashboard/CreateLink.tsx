import { useCallback, useEffect, useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { DashboardShell } from "../../components/DashboardShell";
import { EmptyState } from "../../components/EmptyState";
import { Icon } from "../../components/Icon";
import { api, isApiError, type CreatedLink, type Level } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import { LOCALE_NAMES, type Locale } from "../../lib/i18n";
import s from "./CreateLink.module.css";

const EXPIRY = [
  { label: "1 hour", seconds: 3600 },
  { label: "24 hours", seconds: 86_400 },
  { label: "7 days", seconds: 604_800 },
];

// Every journey pack, named in its own language (G11.4).
const LOCALES = (Object.keys(LOCALE_NAMES) as Locale[]).map((value) => ({ value, label: LOCALE_NAMES[value] }));

/** Create a hosted verification link and hand it to whoever needs to send it.
    Links created here are LIVE sessions — the same thing the API mints for a
    live key — so the page says so rather than letting it be a surprise. */
export function CreateLink() {
  const [levels, setLevels] = useState<Level[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [level, setLevel] = useState("");
  const [reference, setReference] = useState("");
  const [expires, setExpires] = useState(86_400);
  const [locale, setLocale] = useState("en");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedLink[]>([]);
  const [copied, setCopied] = useState<string | null>(null);

  const loadLevels = useCallback(async () => {
    setLoadError(null);
    try {
      const rows = await api.levels();
      setLevels(rows);
      setLevel((current) => current || rows[0]?.id || "");
    } catch (e) {
      setLoadError(isApiError(e) ? e.message : "Couldn't load levels.");
      setLevels([]);
    }
  }, []);

  useEffect(() => {
    void loadLevels();
  }, [loadLevels]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!level) return;
    setBusy(true);
    setError(null);
    try {
      const link = await api.createLink({
        level,
        reference: reference.trim(),
        locale,
        expires_in: expires,
      });
      setCreated((prev) => [link, ...prev]);
      setReference("");
    } catch (err) {
      setError(isApiError(err) ? err.message : "Couldn't create the link.");
    } finally {
      setBusy(false);
    }
  }

  function copy(url: string) {
    navigator.clipboard
      .writeText(url)
      .then(() => {
        setCopied(url);
        window.setTimeout(() => setCopied((c) => (c === url ? null : c)), 2000);
      })
      .catch(() => setError("Couldn't copy — select the link and copy it manually."));
  }

  const newest = created[0] ?? null;

  return (
    <DashboardShell title="Create link">
      {loadError ? (
        <EmptyState
          icon="linkOff"
          title="Couldn't load levels"
          body={loadError}
          action={<Button onClick={() => void loadLevels()}>Try again</Button>}
        />
      ) : levels && levels.length === 0 ? (
        <EmptyState
          icon="info"
          title="No levels configured"
          body="A level defines which documents and steps a verification runs. Create one with POST /v1/levels using an API key, then come back."
        />
      ) : (
        <div className={s.layout}>
          <Card className={s.form}>
            <form onSubmit={submit} className={s.fields}>
              <div className="field">
                <label className="field__label" htmlFor="cl-level">
                  Level
                </label>
                <select
                  id="cl-level"
                  className="field__input"
                  value={level}
                  onChange={(e) => setLevel(e.target.value)}
                  disabled={!levels}
                >
                  {(levels ?? []).map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name} ({l.id})
                    </option>
                  ))}
                </select>
                <p className="field__hint">Which documents and checks this verification runs.</p>
              </div>

              <div className="field">
                <label className="field__label" htmlFor="cl-ref">
                  Your reference
                </label>
                <input
                  id="cl-ref"
                  className="field__input"
                  value={reference}
                  onChange={(e) => setReference(e.target.value)}
                  placeholder="customer-1043"
                />
                <p className="field__hint">
                  Your own id for this person. It comes back on every webhook.
                </p>
              </div>

              <div className="field">
                <label className="field__label" htmlFor="cl-exp">
                  Link expires in
                </label>
                <select
                  id="cl-exp"
                  className="field__input"
                  value={expires}
                  onChange={(e) => setExpires(Number(e.target.value))}
                >
                  {EXPIRY.map((o) => (
                    <option key={o.seconds} value={o.seconds}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field">
                <label className="field__label" htmlFor="cl-locale">
                  Language
                </label>
                <select
                  id="cl-locale"
                  className="field__input"
                  value={locale}
                  onChange={(e) => setLocale(e.target.value)}
                >
                  {LOCALES.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>

              <Button type="submit" block loading={busy} disabled={!level}>
                Create link
              </Button>

              {error ? (
                <p className={`t-small ${s.error}`} role="alert">
                  <Icon name="alert" size={16} aria-hidden="true" />
                  <span>{error}</span>
                </p>
              ) : null}

              <p className={`t-caption ${s.note}`}>
                Links created here are live verifications and count towards usage.
              </p>
            </form>
          </Card>

          <div className={s.results}>
            {newest ? (
              <Card className={s.newest}>
                <p className="t-body-strong">Ready to send</p>
                <p className={`t-small ${s.newestMeta}`}>
                  {newest.reference || "no reference"} · {newest.level}
                </p>
                <div className={s.urlRow}>
                  <code className={`t-mono ${s.url}`}>{newest.url}</code>
                  <div className={s.urlActions}>
                    <Button variant="secondary" onClick={() => copy(newest.url)}>
                      <span className={s.copyInner}>
                        <Icon name={copied === newest.url ? "check" : "copy"} size={16} />
                        {copied === newest.url ? "Copied" : "Copy"}
                      </span>
                    </Button>
                    <a className="btn btn--tertiary" href={newest.url} target="_blank" rel="noopener noreferrer">
                      Open
                    </a>
                  </div>
                </div>
              </Card>
            ) : (
              <Card className={s.placeholder}>
                <span className="icon-chip" aria-hidden="true">
                  <Icon name="compass" size={22} />
                </span>
                <p className="t-body">
                  Your new link appears here, ready to copy. Send it however you already reach the
                  customer — SMS, email, in-app.
                </p>
              </Card>
            )}

            {created.length > 1 ? (
              <Card className={s.recent}>
                <p className="t-body-strong">Created in this session</p>
                <ul className={s.recentList}>
                  {created.slice(1).map((link) => (
                    <li key={link.id} className={s.recentItem}>
                      <span className={s.recentHead}>
                        <span className="t-body-strong">{link.reference || link.id}</span>
                        <span className="t-caption">{formatDateTime(link.created_at)}</span>
                      </span>
                      <span className={s.urlRow}>
                        <code className={`t-mono ${s.url}`}>{link.url}</code>
                        <Button variant="tertiary" onClick={() => copy(link.url)}>
                          {copied === link.url ? "Copied" : "Copy"}
                        </Button>
                      </span>
                    </li>
                  ))}
                </ul>
              </Card>
            ) : null}
          </div>
        </div>
      )}
    </DashboardShell>
  );
}
