import { lazy, Suspense, useEffect, type ReactNode } from "react";
import { createBrowserRouter, Navigate, Outlet, RouterProvider, useLocation, useRouteError } from "react-router-dom";
import { useIsDesktop } from "./lib/device";
import { useT } from "./lib/i18n";
import { journey } from "./lib/journey";

// Product landing (root)
import { Landing } from "./routes/marketing/Landing";

// Journey (end-user verification flow)
import { ResolveSession } from "./routes/journey/ResolveSession";
import { Welcome } from "./routes/journey/Welcome";
import { Consent } from "./routes/journey/Consent";
import { CameraPermission } from "./routes/journey/CameraPermission";
import { DocumentSelect } from "./routes/journey/DocumentSelect";
import { CaptureDocument } from "./routes/journey/CaptureDocument";
import { Extracting } from "./routes/journey/Extracting";
import { ConfirmFields } from "./routes/journey/ConfirmFields";
import { Disclose } from "./routes/journey/Disclose";
import { Selfie } from "./routes/journey/Selfie";
import { KeepCredential } from "./routes/journey/KeepCredential";
import { Result } from "./routes/journey/Result";
import { DesktopHandoff } from "./routes/journey/DesktopHandoff";
import { SessionUnavailable } from "./routes/journey/SessionUnavailable";
import { UnsupportedBrowser } from "./routes/journey/UnsupportedBrowser";

// Dashboard (ops)
import { Gate } from "./routes/dashboard/Gate";

// The ops dashboard is lazy: applicants (the overwhelming majority of visits,
// on phones) never download its tables, QR codes or the diagnosis panel —
// it was ~40% of the bundle.
// The holder wallet is lazy for the same reason the dashboard is: an applicant
// walking the journey never opens it. A holder arriving at /w weeks later is a
// separate visit and can afford its own chunk.
const Wallet = lazy(() => import("./routes/journey/Wallet").then((m) => ({ default: m.Wallet })));

const Overview = lazy(() => import("./routes/dashboard/Overview").then((m) => ({ default: m.Overview })));
const SessionsList = lazy(() => import("./routes/dashboard/SessionsList").then((m) => ({ default: m.SessionsList })));
const ReviewQueue = lazy(() => import("./routes/dashboard/SessionsList").then((m) => ({ default: m.ReviewQueue })));
const SessionDetail = lazy(() => import("./routes/dashboard/SessionDetail").then((m) => ({ default: m.SessionDetail })));
const CreateLink = lazy(() => import("./routes/dashboard/CreateLink").then((m) => ({ default: m.CreateLink })));
const ApiKeys = lazy(() => import("./routes/dashboard/ApiKeys").then((m) => ({ default: m.ApiKeys })));
const Levels = lazy(() => import("./routes/dashboard/Levels").then((m) => ({ default: m.Levels })));
const Webhooks = lazy(() => import("./routes/dashboard/Webhooks").then((m) => ({ default: m.Webhooks })));
const Team = lazy(() => import("./routes/dashboard/Team").then((m) => ({ default: m.Team })));
const Analytics = lazy(() => import("./routes/dashboard/Analytics").then((m) => ({ default: m.Analytics })));
const Billing = lazy(() => import("./routes/dashboard/Billing").then((m) => ({ default: m.Billing })));
const Settings = lazy(() => import("./routes/dashboard/Settings").then((m) => ({ default: m.Settings })));

/** Auth gate + suspense boundary for the lazy dashboard chunk. */
function Dash({ children }: { children: ReactNode }) {
  const t = useT();
  return (
    <Gate>
      <Suspense fallback={<main className="page page--center"><p className="t-body">{t("common.loading")}</p></main>}>
        {children}
      </Suspense>
    </Gate>
  );
}

/** Suspense boundary for the lazy wallet chunk. */
function Held() {
  const t = useT();
  return (
    <Suspense fallback={<main className="page page--center"><p className="t-body">{t("common.loading")}</p></main>}>
      <Wallet />
    </Suspense>
  );
}

/** Root is the product landing — unless this tab is carrying a session token,
    in which case the visitor is an applicant and the journey bootstrap owns the
    screen. Same rule for any unknown path, so a static host that serves
    /index.html for everything still resumes a verification. */
function Root() {
  return journey.token ? <ResolveSession /> : <Landing />;
}

/** Camera-dependent steps: on a desktop, redirect to the phone hand-off. */
function PhoneOnly({ children }: { children: ReactNode }) {
  const isDesktop = useIsDesktop();
  if (isDesktop) return <Navigate to="/continue" replace />;
  return <>{children}</>;
}

/** Tells the Web SDK host page which screen the applicant is on (a route name,
    never data). No-op outside embed mode, so it costs nothing everywhere else. */
function EmitStep() {
  const location = useLocation();
  useEffect(() => {
    const path = location.pathname.replace(/^\/(s\/.*)?/, "");
    journey.emit("step", { name: !path || path === "index.html" ? "resolve" : path });
  }, [location.pathname]);
  return <Outlet />;
}

/** Branded fallback for any unhandled render/loader error (global boundary). */
function RouteError() {
  const error = useRouteError();
  const t = useT();
  if (import.meta.env.DEV) console.error(error);
  return (
    <main className="page page--center">
      <h1 className="t-display-lg">{t("app.errorTitle")}</h1>
      <p className="t-body">{t("app.errorBody")}</p>
      <a className="btn btn--secondary" href="/">
        {t("app.backToStart")}
      </a>
    </main>
  );
}

const router = createBrowserRouter([
  {
    path: "/",
    element: <EmitStep />,
    errorElement: <RouteError />,
    children: [
      { index: true, element: <Root /> },
      // The hosted link: always the journey bootstrap, which reads the
      // session's real status and routes to the first incomplete step.
      { path: "s/:token", element: <ResolveSession /> },

      { path: "welcome", element: <Welcome /> },
      { path: "consent", element: <Consent /> },
      { path: "permission", element: <CameraPermission /> },
      { path: "document", element: <DocumentSelect /> },
      { path: "capture", element: <PhoneOnly><CaptureDocument /></PhoneOnly> },
      { path: "extracting", element: <Extracting /> },
      { path: "confirm", element: <ConfirmFields /> },
      { path: "disclose", element: <Disclose /> },
      { path: "selfie", element: <PhoneOnly><Selfie /></PhoneOnly> },
      { path: "result", element: <Result /> },
      { path: "keep", element: <KeepCredential /> },
      // The holder's own wallet (G6.6). No session token: it is reached by
      // passkey or by the emailed link, long after the journey is over.
      { path: "w", element: <Held /> },
      { path: "w/:link", element: <Held /> },
      { path: "continue", element: <DesktopHandoff /> },
      { path: "unavailable", element: <SessionUnavailable /> },
      { path: "unsupported", element: <UnsupportedBrowser /> },

      // Dashboard
      { path: "dashboard", element: <Dash><Overview /></Dash> },
      { path: "dashboard/sessions", element: <Dash><SessionsList /></Dash> },
      { path: "dashboard/sessions/:id", element: <Dash><SessionDetail /></Dash> },
      { path: "dashboard/review", element: <Dash><ReviewQueue /></Dash> },
      { path: "dashboard/create", element: <Dash><CreateLink /></Dash> },
      { path: "dashboard/keys", element: <Dash><ApiKeys /></Dash> },
      { path: "dashboard/levels", element: <Dash><Levels /></Dash> },
      { path: "dashboard/webhooks", element: <Dash><Webhooks /></Dash> },
      { path: "dashboard/team", element: <Dash><Team /></Dash> },
      { path: "dashboard/analytics", element: <Dash><Analytics /></Dash> },
      { path: "dashboard/billing", element: <Dash><Billing /></Dash> },
      { path: "dashboard/settings", element: <Dash><Settings /></Dash> },

      // The dashboard used to live under /app; keep those links working.
      { path: "app", element: <Navigate to="/dashboard/sessions" replace /> },
      { path: "app/review", element: <Navigate to="/dashboard/review" replace /> },
      { path: "app/*", element: <Navigate to="/dashboard" replace /> },

      // Unknown paths (including a static-host /index.html entry) fall back to
      // the root, which is the landing page or the journey depending on token.
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);

export function App() {
  return <RouterProvider router={router} />;
}
