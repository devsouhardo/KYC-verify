import { useSyncExternalStore } from "react";

// "Desktop experience" = a wide screen (>=1024px). Phones never reach this width
// even in landscape (~932px max), so it cleanly separates them; these users get
// the QR hand-off to a phone with a rear camera. (Width beats pointer/hover
// queries, which headless + some touch-laptops report unreliably.)
const QUERY = "(min-width: 1024px)";

export function isDesktopExperience(): boolean {
  return typeof window !== "undefined" && window.matchMedia(QUERY).matches;
}

// In-app webviews (Instagram/Facebook/Messenger/TikTok/Line/WeChat) block or break
// getUserMedia, so the journey can't capture. UA sniffing is the only practical
// signal; these tokens are stable and documented by the vendors.
// "; wv)" is Android's generic WebView marker — the biggest source of
// "permission allowed but camera says denied" reports.
const WEBVIEW_UA = /FBAN|FBAV|FB_IAB|Instagram|Messenger|TikTok|musical_ly|Line\/|MicroMessenger|WhatsApp|Snapchat|Twitter|; wv\)|GSA\//i;

export function isInAppWebview(): boolean {
  return typeof navigator !== "undefined" && WEBVIEW_UA.test(navigator.userAgent);
}

export function useIsDesktop(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const mql = window.matchMedia(QUERY);
      mql.addEventListener("change", onChange);
      return () => mql.removeEventListener("change", onChange);
    },
    isDesktopExperience,
    () => true,
  );
}
