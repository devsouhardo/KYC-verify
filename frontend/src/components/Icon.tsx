import type { ReactNode, SVGProps } from "react";

/** Coherent monoline icon set — the Wise look, in the brand palette. Replaces
    emoji (which render inconsistently on the low-end Android these users carry)
    with crafted SVG that inherits `currentColor`, so a forest chip renders a
    forest glyph and a lime chip a forest-on-lime one. 24px grid, 1.75 stroke,
    round caps. Decorative by default (`aria-hidden`); pass `title` for a labelled
    standalone icon. */
export type IconName =
  | "id"
  | "doc"
  | "camera"
  | "cameraOff"
  | "selfie"
  | "face"
  | "sun"
  | "clock"
  | "shield"
  | "shieldCheck"
  | "lock"
  | "eye"
  | "aim"
  | "linkOff"
  | "compass"
  | "check"
  | "x"
  | "search"
  | "alert"
  | "upload"
  | "retake"
  | "phone"
  | "arrowRight"
  | "chevronDown"
  | "sparkle"
  | "copy"
  | "key"
  | "globe"
  | "info"
  | "bolt";

const DOT = { fill: "currentColor", stroke: "none" } as const;

const PATHS: Record<IconName, ReactNode> = {
  id: (
    <>
      <rect x="2.5" y="5" width="19" height="14" rx="2.6" />
      <circle cx="8" cy="11" r="2" />
      <path d="M4.8 16c.7-1.7 1.9-2.6 3.2-2.6s2.5.9 3.2 2.6" />
      <path d="M14 10h4.2M14 13h4.2" />
    </>
  ),
  doc: (
    <>
      <path d="M6.5 3.5h7L18.5 8v11a1.5 1.5 0 0 1-1.5 1.5H6.5A1.5 1.5 0 0 1 5 19V5A1.5 1.5 0 0 1 6.5 3.5Z" />
      <path d="M13.5 3.5V8h4.5" />
      <path d="M8.5 12.5h6M8.5 15.5h4" />
    </>
  ),
  camera: (
    <>
      <rect x="2.5" y="7" width="19" height="12" rx="2.6" />
      <path d="M8.2 7l1.1-2h5.4l1.1 2" />
      <circle cx="12" cy="13" r="3.2" />
    </>
  ),
  cameraOff: (
    <>
      <rect x="2.5" y="7" width="19" height="12" rx="2.6" />
      <path d="M8.2 7l1.1-2h5.4l1.1 2" />
      <circle cx="12" cy="13" r="3.2" />
      <path d="M4 4l16 16" />
    </>
  ),
  selfie: (
    <>
      <path d="M12 3.5c3.6 0 6.3 3.4 6.3 8.2S15.6 20.5 12 20.5 5.7 16.5 5.7 11.7 8.4 3.5 12 3.5Z" />
      <circle cx="12" cy="10.5" r="2.4" />
      <path d="M8.2 16.2a4 4 0 0 1 7.6 0" />
    </>
  ),
  face: (
    <>
      <circle cx="12" cy="8.5" r="4" />
      <path d="M5.2 19.5a6.8 6.8 0 0 1 13.6 0" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="3.8" />
      <path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M17 17l1.6 1.6M18.4 5.6L16.8 7.2M7.2 16.8l-1.6 1.6" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.2V12l3.2 2" />
    </>
  ),
  shield: <path d="M12 3l7 2.8v5.4c0 4.6-3 7.6-7 9-4-1.4-7-4.4-7-9V5.8z" />,
  shieldCheck: (
    <>
      <path d="M12 3l7 2.8v5.4c0 4.6-3 7.6-7 9-4-1.4-7-4.4-7-9V5.8z" />
      <path d="M8.8 11.8l2.2 2.2 4.2-4.4" />
    </>
  ),
  lock: (
    <>
      <rect x="4.8" y="10.4" width="14.4" height="9.2" rx="2.2" />
      <path d="M8 10.4V8a4 4 0 0 1 8 0v2.4" />
      <path d="M12 14v2.4" />
    </>
  ),
  eye: (
    <>
      <path d="M2.6 12S6 5.6 12 5.6 21.4 12 21.4 12 18 18.4 12 18.4 2.6 12 2.6 12Z" />
      <circle cx="12" cy="12" r="2.6" />
    </>
  ),
  aim: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <circle cx="12" cy="12" r="4" />
      <circle cx="12" cy="12" r="0.7" {...DOT} />
    </>
  ),
  linkOff: (
    <>
      <path d="M10.5 13.6a3.3 3.3 0 0 1 0-4.7l1.4-1.4" />
      <path d="M13.5 10.4a3.3 3.3 0 0 1 0 4.7l-1.4 1.4" />
      <path d="M4.5 4.5l15 15" />
    </>
  ),
  compass: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M15.6 8.4l-2 5.2-5.2 2 2-5.2z" />
      <circle cx="12" cy="12" r="0.7" {...DOT} />
    </>
  ),
  check: <path d="M5 12.5l4.6 4.5L19 7.5" />,
  x: <path d="M7 7l10 10M17 7L7 17" />,
  search: (
    <>
      <circle cx="11" cy="11" r="6" />
      <path d="M19.5 19.5l-4.2-4.2" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4.2l8.6 15H3.4z" />
      <path d="M12 10v4" />
      <circle cx="12" cy="16.8" r="0.7" {...DOT} />
    </>
  ),
  upload: (
    <>
      <path d="M12 15.2V4.4" />
      <path d="M7.6 8.8L12 4.4l4.4 4.4" />
      <path d="M5 15.6V18a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-2.4" />
    </>
  ),
  retake: (
    <>
      <path d="M19.5 12a7.5 7.5 0 1 1-2.4-5.5" />
      <path d="M19.7 4.5V9h-4.5" />
    </>
  ),
  phone: (
    <>
      <rect x="6.8" y="3" width="10.4" height="18" rx="2.6" />
      <path d="M10.6 18h2.8" />
    </>
  ),
  arrowRight: <path d="M4.5 12h14.2M12.6 5.8L19 12l-6.4 6.2" />,
  chevronDown: <path d="M6 9.5l6 6 6-6" />,
  sparkle: <path d="M12 3.4l1.7 5.1 5.1 1.7-5.1 1.7L12 17l-1.7-5.1L5.2 10.2l5.1-1.7z" />,
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2.2" />
      <path d="M6 15.5H5A2 2 0 0 1 3 13.5V5A2 2 0 0 1 5 3h8.5A2 2 0 0 1 15.5 5v1" />
    </>
  ),
  key: (
    <>
      <circle cx="8" cy="15" r="3.6" />
      <path d="M10.6 12.4L20 3M16.8 6.2l2.2 2.2M13.9 9.1l2.2 2.2" />
    </>
  ),
  globe: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.5 12h17" />
      <path d="M12 3.5c2.4 2.3 3.7 5.3 3.7 8.5S14.4 18.2 12 20.5c-2.4-2.3-3.7-5.3-3.7-8.5S9.6 5.8 12 3.5Z" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 11v5" />
      <circle cx="12" cy="8" r="0.7" {...DOT} />
    </>
  ),
  bolt: <path d="M13 3L5 13.5h5.5L11 21l8-10.5h-5.5z" />,
};

interface IconProps extends Omit<SVGProps<SVGSVGElement>, "name"> {
  name: IconName;
  size?: number | string;
  /** Accessible name. Omit (default) to render decorative + aria-hidden. */
  title?: string;
}

export function Icon({ name, size = 24, title, strokeWidth = 1.75, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true}
      focusable="false"
      {...rest}
    >
      {title ? <title>{title}</title> : null}
      {PATHS[name]}
    </svg>
  );
}
