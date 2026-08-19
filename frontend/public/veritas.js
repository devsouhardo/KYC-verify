/* Veritas Web SDK v1 — embeds the hosted verification journey in the
 * customer's page. No build step, no dependencies; served from the verify
 * domain so the SDK and the journey it frames always match.
 *
 *   <script src="https://<verify-domain>/veritas.js"></script>
 *   const kyc = Veritas.mount({
 *     url: session.url,            // from POST /v1/sessions (your backend)
 *     container: "#kyc",           // element or selector to fill
 *     onComplete: ({ status }) => {},  // approved | declined | review | expired | canceled
 *     onError:    ({ code })   => {},  // e.g. "unavailable"
 *     onEvent:    (type, data) => {},  // every event, incl. "ready"
 *   });
 *   kyc.unmount();
 *
 * The frame needs camera access: the SDK sets allow="camera; microphone" on
 * the iframe, and the HOST page's Permissions-Policy (if any) must delegate
 * camera to the verify origin — see the integration doc.
 */
(function () {
  "use strict";

  function mount(opts) {
    if (!opts || !opts.url) throw new Error("Veritas.mount: `url` (from POST /v1/sessions) is required");
    var container =
      typeof opts.container === "string" ? document.querySelector(opts.container) : opts.container;
    if (!container) throw new Error("Veritas.mount: container not found");

    var origin = new URL(opts.url).origin;
    var iframe = document.createElement("iframe");
    iframe.src = opts.url + (opts.url.indexOf("?") === -1 ? "?" : "&") + "embed=1";
    iframe.allow = "camera; microphone";
    iframe.title = "Identity verification";
    iframe.style.cssText = "width:100%;height:100%;min-height:480px;border:0;display:block";

    function onMessage(e) {
      // Only the framed journey speaks this shape; payloads are status strings
      // only (never applicant data), set by the journey's emit().
      if (e.origin !== origin || !e.data || e.data.veritas !== true) return;
      var type = e.data.type;
      var data = {};
      for (var k in e.data) if (k !== "veritas" && k !== "type") data[k] = e.data[k];
      if (opts.onEvent) opts.onEvent(type, data);
      if (type === "completed" && opts.onComplete) opts.onComplete(data);
      if (type === "error" && opts.onError) opts.onError(data);
    }

    window.addEventListener("message", onMessage);
    container.appendChild(iframe);

    return {
      unmount: function () {
        window.removeEventListener("message", onMessage);
        iframe.remove();
      },
    };
  }

  window.Veritas = { mount: mount };
})();
