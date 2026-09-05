import "@fontsource-variable/manrope";
import "@fontsource-variable/inter";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/components.css";
import "./styles/components2.css";
import "./styles/motion.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { localeForSession, setLocale } from "./lib/i18n";

const root = document.getElementById("root");
if (!root) throw new Error("Root element #root not found");

// A refresh mid-journey lands on a route (/welcome, /capture) and never
// re-runs the bootstrap that set the language, so restore the tab's pick or
// the session's locale before anything renders in English first.
await setLocale(localeForSession());

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
