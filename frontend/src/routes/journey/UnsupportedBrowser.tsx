import { useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import s from "./Terminal.module.css";

const STEPS = [
  { n: "1", title: "Open this app's menu", body: "Look for ⋯ or ⋮, usually top-right." },
  { n: "2", title: "Choose “Open in browser”", body: "Chrome or Safari — your normal browser." },
  { n: "3", title: "Continue there", body: "The camera step works once you're out of the app." },
];

/** Unsupported browser / in-app webview (`session-unavailable` → unsupported).
    In-app webviews (Instagram, Facebook, etc.) block the camera, so we route the
    user to their real browser. Copy-link is the concrete recovery. */
export function UnsupportedBrowser() {
  const [copied, setCopied] = useState(false);
  // Android webviews honor intent:// URIs, which hop straight to the default
  // browser — the one-tap escape. iOS has no equivalent; copy-link it is.
  const isAndroid = /Android/i.test(navigator.userAgent);

  function openInBrowser() {
    const u = new URL(window.location.href);
    window.location.href = `intent://${u.host}${u.pathname}${u.search}#Intent;scheme=https;action=android.intent.action.VIEW;end`;
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // Clipboard blocked in this webview — the numbered steps still apply.
    }
  }

  return (
    <main className="page page--center">
      <span className="motif-hero" aria-hidden="true">
        <Icon name="compass" size={38} />
      </span>
      <div className={`stack-sm ${s.copy}`}>
        <h1 className="t-display-lg" role="status">
          Open in your browser
        </h1>
        <p className="t-body-lg">
          For your security, the camera step needs your normal browser. Open this page in Chrome or
          Safari to continue.
        </p>
      </div>

      <Card tone="sage" className={s.steps}>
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

      {isAndroid ? (
        <Button block onClick={openInBrowser}>
          <span className={s.btnInner}>
            <Icon name="compass" size={20} />
            Open in browser
          </span>
        </Button>
      ) : null}
      <Button block variant={isAndroid ? "secondary" : undefined} onClick={copyLink}>
        <span className={s.btnInner}>
          <Icon name={copied ? "check" : "copy"} size={20} />
          {copied ? "Link copied" : "Copy link"}
        </span>
      </Button>
      <p className={`t-small ${s.muted}`} role="status" aria-live="polite">
        {copied ? "Link copied — paste it into Chrome or Safari." : " "}
      </p>
    </main>
  );
}
