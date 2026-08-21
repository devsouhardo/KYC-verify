import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { isSignedIn, signOut } from "../lib/auth";
import { Logo } from "./Logo";

const NAV = [
  { to: "/dashboard", label: "Overview", end: true },
  { to: "/dashboard/sessions", label: "Sessions", end: false },
  { to: "/dashboard/review", label: "Review", end: false },
  { to: "/dashboard/analytics", label: "Analytics", end: false },
  { to: "/dashboard/create", label: "Create link", end: false },
  { to: "/dashboard/keys", label: "API keys", end: false },
  { to: "/dashboard/levels", label: "Levels", end: false },
  { to: "/dashboard/webhooks", label: "Webhooks", end: false },
  { to: "/dashboard/team", label: "Team", end: false },
  { to: "/dashboard/billing", label: "Billing", end: false },
  { to: "/dashboard/settings", label: "Settings", end: false },
];

/** Ops dashboard frame: sidebar + top bar + content. Sidebar collapses to a
    drawer on mobile. Sign-in lives outside this app — cloud deployments are
    fronted by Identity Platform, local mode by the X-Dev-Customer header. */
export function DashboardShell({
  title,
  back,
  actions,
  children,
}: {
  title: string;
  /** Parent screen for detail pages — renders a chevron link BEFORE the title
      (back affordances live at the start of the reading direction, not far right). */
  back?: { label: string; to: string };
  actions?: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);

  return (
    <div className={["dash", open ? "dash--drawer-open" : ""].filter(Boolean).join(" ")}>
      <aside className="dash__side">
        <div className="dash__brand">
          <NavLink to="/" aria-label="Veritas home">
            <Logo />
          </NavLink>
        </div>
        <NavLink to="/dashboard/create" onClick={() => setOpen(false)} className="dash__new">
          + Create link
        </NavLink>
        <nav className="dash__nav" aria-label="Dashboard">
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              onClick={() => setOpen(false)}
              className={({ isActive }) => (isActive ? "dash__link dash__link--active" : "dash__link")}
            >
              {n.label}
            </NavLink>
          ))}
        </nav>
        {/* Only offered when there is a real session to end — a local dev
            identity comes from the URL, so there is nothing to sign out of. */}
        {isSignedIn() ? (
          <button type="button" className="dash__logout" onClick={signOut}>
            Sign out
          </button>
        ) : null}
      </aside>
      {open ? <div className="dash__scrim" onClick={() => setOpen(false)} aria-hidden="true" /> : null}
      <div className="dash__main">
        <header className="dash__top">
          <button className="dash__menu" onClick={() => setOpen((v) => !v)} aria-label="Toggle menu">
            ☰
          </button>
          {back ? (
            <NavLink to={back.to} className="dash__back">
              <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
                <path d="M12.5 4L7 10l5.5 6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              {back.label}
            </NavLink>
          ) : null}
          <h1 className="t-h1 dash__title">{title}</h1>
          <div className="dash__actions">{actions}</div>
        </header>
        <div className="dash__content">{children}</div>
      </div>
    </div>
  );
}
