import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Icon } from "../../components/Icon";
import { Logo } from "../../components/Logo";
import { ResultBanner } from "../../components/ResultBanner";
import { api, isTerminal, type TerminalStatus } from "../../lib/api";
import { journey } from "../../lib/journey";
import s from "./Result.module.css";

const REDIRECT_DELAY_MS = 2500;

interface Copy {
  banner: "approved" | "rejected" | "review";
  title: string;
  body: string;
  /** Shown under the banner when there's nothing more for the applicant to do. */
  note?: string;
}

const COPY: Record<TerminalStatus, Copy> = {
  approved: {
    banner: "approved",
    title: "You're verified",
    body: "Thanks — we've confirmed your identity.",
    note: "You can head back to the company that sent you here.",
  },
  review: {
    banner: "review",
    title: "We're taking a closer look",
    body: "A person is reviewing your details. You'll hear back from the company that sent you here, usually within a few hours.",
    note: "Nothing more is needed from you right now.",
  },
  declined: {
    banner: "rejected",
    title: "We couldn't verify your identity this time",
    body: "We weren't able to confirm your identity from the photos you shared.",
    note: "If you think this is a mistake, contact the company that sent you here.",
  },
  expired: {
    banner: "rejected",
    title: "This link has expired",
    body: "Verification links are short-lived for your security.",
    note: "Ask the company that sent it for a new link.",
  },
  canceled: {
    banner: "rejected",
    title: "This verification was cancelled",
    body: "Nothing further was collected.",
    note: "Ask the company that sent you here if you need to start again.",
  },
  abandoned_consent: {
    banner: "rejected",
    title: "Verification not started",
    body: "You chose not to continue, so nothing was collected.",
    note: "You can safely close this page.",
  },
};

/** The journey's only terminal screen. The status comes from the server (either
    the decision call or the bootstrap), never from anything the client inferred. */
export function Result() {
  const [params] = useSearchParams();
  const raw = params.get("status") ?? "";
  const status: TerminalStatus = isTerminal(raw as TerminalStatus) ? (raw as TerminalStatus) : "review";
  // G9.2: a review can sit for hours, so a resuming applicant with a decision
  // email on file is told they can leave, instead of just that there's
  // nothing left to do.
  const copy =
    status === "review" && journey.bootstrap?.notify_opt_in
      ? { ...COPY[status], note: "You can close this page — we'll email you the moment a decision is ready." }
      : COPY[status];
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
      <Logo />

      <div ref={headingRef} tabIndex={-1} className={s.focus}>
        <ResultBanner status={copy.banner} title={copy.title} body={copy.body} />
      </div>

      {copy.note ? <p className={`t-body ${s.help}`}>{copy.note}</p> : null}

      {/* The offer sits above the hand-back, as its own decision: the result
          screen keeps its clean finish and this is a separate thing to say
          yes to (G6.6, direction B). */}
      {keepable ? (
        <Link className="btn btn--primary btn--block" to="/keep">
          Keep a copy for next time
        </Link>
      ) : null}

      {/* A real focusable link, so the hand-back still works if a webview
          blocks the scripted redirect. Hidden when embedded: navigating the
          SDK iframe to the customer's site would nest their page in a frame. */}
      {redirectUrl && !journey.embedded ? (
        <a className="btn btn--secondary btn--block" href={redirectUrl}>
          Return to the app that sent you
        </a>
      ) : null}

      <p className="journey__secured">
        <Icon name="lock" size={12} />
        Secured by Veritas
      </p>
    </main>
  );
}
