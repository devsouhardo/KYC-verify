import type { ReactNode } from "react";
import { createBrowserRouter, Navigate, RouterProvider, useRouteError } from "react-router-dom";
import { useIsDesktop } from "./lib/device";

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
import { ReviewQueue, SessionsList } from "./routes/dashboard/SessionsList";
import { SessionDetail } from "./routes/dashboard/SessionDetail";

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
      // Every entry point lands on the bootstrap, which reads the session's
      // real status and routes to the first incomplete step.
      { index: true, element: <ResolveSession /> },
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
      { path: "app", element: <SessionsList /> },
      { path: "app/review", element: <ReviewQueue /> },
      { path: "app/sessions/:id", element: <SessionDetail /> },

      // Unknown paths (including a static-host /index.html entry) re-bootstrap.
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
]);

export function App() {
  return <RouterProvider router={router} />;
}
