import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ResultBanner } from "../../components/ResultBanner";
import { SecuredFooter } from "../../components/SecuredFooter";
import { TenantLogo } from "../../components/TenantLogo";
import { api, isTerminal, type TerminalStatus } from "../../lib/api";
import { useT } from "../../lib/i18n";
import { journey } from "../../lib/journey";
import s from "./Result.module.css";

const REDIRECT_DELAY_MS = 2500;

/** Banner tone per outcome; the words are `result.<key>Title|Body|Note`. */
type ResultKey = "approved" | "review" | "declined" | "expired" | "canceled" | "abandoned";
const BANNER: Record<TerminalStatus, { banner: "approved" | "rejected" | "review"; key: ResultKey }> = {
  approved: { banner: "approved", key: "approved" },
  review: { banner: "review", key: "review" },
  declined: { banner: "rejected", key: "declined" },
  expired: { banner: "rejected", key: "expired" },
  canceled: { banner: "rejected", key: "canceled" },
  abandoned_consent: { banner: "rejected", key: "abandoned" },
};

/** The journey's only terminal screen. The status comes from the server (either
    the decision call or the bootstrap), never from anything the client inferred. */
export function Result() {
  const [params] = useSearchParams();
  const raw = params.get("status") ?? "";
  const status: TerminalStatus = isTerminal(raw as TerminalStatus) ? (raw as TerminalStatus) : "review";
  const t = useT();
  const { banner, key } = BANNER[status];
  // G9.2: a review can sit for hours, so a resuming applicant with a decision
  // email on file is told they can leave, instead of just that there's
  // nothing left to do.
  const copy = {
    banner,
    title: t(`result.${key}Title`),
    body: t(`result.${key}Body`),
    note:
      status === "review" && journey.bootstrap?.notify_opt_in
        ? t("result.reviewNoteEmail")
        : t(`result.${key}Note`),
  };
  const redirectUrl = journey.redirectUrl;
  const headingRef = useRef<HTMLDivElement>(null);
  // The credential offer (G6.6). Asked for rather than assumed: only approved
  // sessions on a credential-issuing level have one, and the offer must not
  // appear on the ones that do not.
  const [keepable, setKeepable] = useState(false);

  // Land focus on the outcome so a screen reader announces it first.
  useEffect(() => {
    headingRef.current?.focus();
  }, []);

  useEffect(() => {
    if (status !== "approved" || journey.embedded) return;
    let cancelled = false;
    api
      .credential()
      .then(() => !cancelled && setKeepable(true))
      .catch(() => undefined); // no credential is the common case, not an error
    return () => {
      cancelled = true;
    };
  }, [status]);

  // Embedded (Web SDK): the host page owns what happens next — tell it the
  // outcome instead of redirecting inside the frame.
  useEffect(() => {
    journey.emit("completed", { status });
  }, [status]);

  // Approved sessions hand the applicant back to whoever sent them, after a
  // beat so the outcome is actually read.
  useEffect(() => {
    if (journey.embedded || status !== "approved" || !redirectUrl || keepable) return;
    const t = window.setTimeout(() => {
      window.location.href = redirectUrl;
    }, REDIRECT_DELAY_MS);
    return () => window.clearTimeout(t);
  }, [status, redirectUrl, keepable]);

  return (
    <main className="page page--center">
      <TenantLogo />

      <div ref={headingRef} tabIndex={-1} className={s.focus}>
        <ResultBanner status={copy.banner} title={copy.title} body={copy.body} />
      </div>

      {copy.note ? <p className={`t-body ${s.help}`}>{copy.note}</p> : null}

      {/* The offer sits above the hand-back, as its own decision: the result
          screen keeps its clean finish and this is a separate thing to say
          yes to (G6.6, direction B). */}
      {keepable ? (
        <Link className="btn btn--primary btn--block" to="/keep">
          {t("result.keepCopy")}
        </Link>
      ) : null}

      {/* A real focusable link, so the hand-back still works if a webview
          blocks the scripted redirect. Hidden when embedded: navigating the
          SDK iframe to the customer's site would nest their page in a frame. */}
      {redirectUrl && !journey.embedded ? (
        <a className="btn btn--secondary btn--block" href={redirectUrl}>
          {t("result.returnToApp")}
        </a>
      ) : null}

      <SecuredFooter />
    </main>
  );
}
