// Device hints sent with POST /j/consent (G3.1) as raw input for risk scoring.
//
// Everything here is either something the browser already puts in every request
// it makes (user agent, language) or a plain property of the device the
// applicant chose to verify on. There is deliberately no canvas, WebGL, font,
// or audio probing, no third-party script, and no value that would identify
// this person on any other site: the point is "does this session look
// automated / does the device match what it claims to be", not "who is this".
// The list below is mirrored field-for-field in docs/privacy.html.

export interface Signals {
  user_agent: string;
  platform: string;
  language: string;
  timezone: string;
  /** Minutes from UTC, positive east (the sign convention humans use). */
  timezone_offset: number;
  screen_w: number;
  screen_h: number;
  pixel_ratio: number;
  /** navigator.webdriver — set by every automation driver that admits to it. */
  webdriver: boolean;
  touch_points: number;
  cores: number;
}

/** Best-effort: every field has a benign default, because a hint that a
    hardened or unusual browser refuses to answer must never block consent. */
export function collectSignals(): Signals {
  const s = window.screen;
  return {
    user_agent: navigator.userAgent.slice(0, 512),
    platform: navigator.platform ?? "",
    language: navigator.language ?? "",
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone ?? "",
    // getTimezoneOffset() is minutes to add to local time to get UTC, i.e. the
    // opposite sign from how offsets are written (UTC+6 -> -360). Flip it.
    timezone_offset: -new Date().getTimezoneOffset(),
    screen_w: s.width,
    screen_h: s.height,
    pixel_ratio: window.devicePixelRatio,
    webdriver: navigator.webdriver === true,
    touch_points: navigator.maxTouchPoints ?? 0,
    cores: navigator.hardwareConcurrency ?? 0,
  };
}
