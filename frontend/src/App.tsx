import type { ReactNode } from "react";
import { createBrowserRouter, Navigate, RouterProvider, useRouteError } from "react-router-dom";
import { useIsDesktop } from "./lib/device";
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
import { Selfie } from "./routes/journey/Selfie";
import { Result } from "./routes/journey/Result";
import { DesktopHandoff } from "./routes/journey/DesktopHandoff";
import { SessionUnavailable } from "./routes/journey/SessionUnavailable";
import { UnsupportedBrowser } from "./routes/journey/UnsupportedBrowser";

// Dashboard (ops)
import { Gate } from "./routes/dashboard/Gate";
import { Overview } from "./routes/dashboard/Overview";
import { ReviewQueue, SessionsList } from "./routes/dashboard/SessionsList";
import { SessionDetail } from "./routes/dashboard/SessionDetail";
import { CreateLink } from "./routes/dashboard/CreateLink";
import { ApiKeys } from "./routes/dashboard/ApiKeys";
import { Levels } from "./routes/dashboard/Levels";
import { Webhooks } from "./routes/dashboard/Webhooks";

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

/** Branded fallback for any unhandled render/loader error (global boundary). */
function RouteError() {
  const error = useRouteError();
  if (import.meta.env.DEV) console.error(error);
  return (
    <main className="page page--center">
      <h1 className="t-display-lg">Something went wrong</h1>
      <p className="t-body">Please reload the page. If it keeps happening, try again shortly.</p>
      <a className="btn btn--secondary" href="/">
        Back to start
      </a>
    </main>
  );
}

const router = createBrowserRouter([
  {
    path: "/",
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
      { path: "selfie", element: <PhoneOnly><Selfie /></PhoneOnly> },
      { path: "result", element: <Result /> },
      { path: "continue", element: <DesktopHandoff /> },
      { path: "unavailable", element: <SessionUnavailable /> },
      { path: "unsupported", element: <UnsupportedBrowser /> },

      // Dashboard
      { path: "dashboard", element: <Gate><Overview /></Gate> },
      { path: "dashboard/sessions", element: <Gate><SessionsList /></Gate> },
      { path: "dashboard/sessions/:id", element: <Gate><SessionDetail /></Gate> },
      { path: "dashboard/review", element: <Gate><ReviewQueue /></Gate> },
      { path: "dashboard/create", element: <Gate><CreateLink /></Gate> },
      { path: "dashboard/keys", element: <Gate><ApiKeys /></Gate> },
      { path: "dashboard/levels", element: <Gate><Levels /></Gate> },
      { path: "dashboard/webhooks", element: <Gate><Webhooks /></Gate> },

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
