import { useState } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { Icon } from "../../components/Icon";
import { useT } from "../../lib/i18n";
import s from "./Terminal.module.css";

/** Unsupported browser / in-app webview (`session-unavailable` → unsupported).
    In-app webviews (Instagram, Facebook, etc.) block the camera, so we route the
    user to their real browser. Copy-link is the concrete recovery. */
export function UnsupportedBrowser() {
  const [copied, setCopied] = useState(false);
  const t = useT();
  const STEPS = [
    { n: "1", title: t("unsupported.step1Title"), body: t("unsupported.step1Body") },
    { n: "2", title: t("unsupported.step2Title"), body: t("unsupported.step2Body") },
    { n: "3", title: t("unsupported.step3Title"), body: t("unsupported.step3Body") },
  ];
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
          {t("unsupported.title")}
        </h1>
        <p className="t-body-lg">{t("unsupported.lede")}</p>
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
            {t("unsupported.openInBrowser")}
          </span>
        </Button>
      ) : null}
      <Button block variant={isAndroid ? "secondary" : undefined} onClick={copyLink}>
        <span className={s.btnInner}>
          <Icon name={copied ? "check" : "copy"} size={20} />
          {copied ? t("unsupported.linkCopied") : t("unsupported.copyLink")}
        </span>
      </Button>
      <p className={`t-small ${s.muted}`} role="status" aria-live="polite">
        {copied ? t("unsupported.copiedHint") : " "}
      </p>
    </main>
  );
}
