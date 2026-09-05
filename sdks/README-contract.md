# Mobile SDK contract

One contract, three implementations (iOS, Android, React Native — see
[README.md](README.md)). Anything here that drifts from the [Web SDK section
of docs/integration.html](../docs/integration.html) is a bug: run
`scripts/check-event-contract.py` before every release.

DEVIATIONS.md settled this as full native capture, not a webview wrapper
(G8) — so unlike `veritas.js`, these SDKs never load the hosted journey UI.
They drive the same `/j/*` state machine directly and render native camera
screens.

## Session handoff

1. Your backend creates a session server-side, same as the web quickstart:
   `POST /v1/sessions` (API key auth) → `{ id, status, url, reference, level,
   created_at }`.
2. `url` is `{VERIFY_BASE_URL}/s/{token}` — the SDK never opens that URL. Take
   the last path segment as the session token and pass only the token to the
   app (over your own authenticated channel, not a public deep link).
3. The app initializes the SDK with that token. The token is the only
   credential the client ever holds — it scopes exactly one session via
   `require_session_token` server-side, nothing more.
4. Session state (progress, uploaded evidence) lives server-side. If the app
   is killed and relaunched with the same token, re-init resumes at the
   session's current step — nothing is re-uploaded. Once `expires_in` has
   elapsed the session expires: `GET /j/session` returns `status: "expired"`,
   `completed` fires with `expired`, and your backend gets
   `verification.expired` to mint a fresh session for re-invite.

### Offline and low-bandwidth delivery

Native capture clients re-encode JPEGs before upload (documents at a moderate
quality and selfie frames at a smaller quality). When the signed-slot request
or PUT cannot reach the network, the compressed bytes and session metadata are
written to app-private durable storage. Android schedules
`OfflineUploadWorker` with WorkManager network constraints and exponential
backoff; iOS schedules an `OfflineUploadQueue` drain through
`BGTaskScheduler`, with the same persisted backoff. iOS hosts register the
stable handler from AppDelegate before other launch work; the handler retains a
queue at the SDK's default Application Support root for the task lifetime.
Signed URLs are never
stored: every retry bootstraps the session and requests a fresh slot.

After a process restart, construct the queue again and drain it when the host
is active. If the session has expired, consume the persisted expiry event,
emit the contract event `{ type: "completed", status: "expired" }`, and ask
the customer backend for a new invite; the SDK cannot mint a replacement
session itself. A queued session leaves an app-private continuation after its
bytes drain. The record includes the upload `kind`, `frame`/`frame_count`, and
next `stage` (`document`, `extract`, `confirm`, `face`, or `decision`), so a
relaunched native/RN coordinator resumes the correct operation instead of
calling `extract` or `face` while bytes are still offline. Resume keeps the
record when the server is still pending or needs another native capture, and
removes it only after a server terminal status; the terminal event is
persisted before delivery and the SDK never invents a decision.

## HTTP surface

Everything below is `/j/*` (journey), authenticated by the session token —
same endpoints the hosted web journey itself calls, so server behavior never
forks per platform. No SDK ever holds an API key.

| Call | Endpoint | Notes |
|---|---|---|
| Bootstrap | `GET /j/session?token=` | `{ status, locale, documents, steps, redirect_url, quality }` — drives which native screens to show, and the capture gate below. Also carries `document_options` (`{id, name, class, sides}` per id in `documents`, from the registry) for a picker that wants labels; additive, native clients may ignore it |
| Consent | `POST /j/consent { token }` | Required before capture; fires `verification.started` webhook |
| Warm the face service | `POST /j/warmup { token }` | Fire from the capture screen so `/j/face` hits a warm instance |
| Request an upload slot | `POST /j/upload-url { token, kind, frame, doc_type?, corners? }` | `kind` is `doc-front` \| `doc-back` \| `selfie`; returns `{ url, path, headers? }` |
| Upload the frame | `PUT` to the returned `url` | **G4 direct-upload**: a V4-signed GCS PUT, bytes never transit the API. Send `headers` verbatim (content-length-range). Local/emulated dev only: the url is `/j/upload-local/{kind}` on the API itself, same request shape |
| Run extraction | `POST /j/extract { token }` | After both doc sides are uploaded; returns fields + portrait or a retry/review reason |
| Confirm fields | `POST /j/confirm { token, edits? }` | Applicant-edited fields are marked `edited: true`, never treated as OCR truth |
| Run liveness + match | `POST /j/face { token, frame_count }` | May return a `challenge` (turn-prompt) requiring another burst before it resolves |
| Abandon | `POST /j/abandon { token }` | Consent decline or explicit exit |

Errors are always `{ "error": { "code", "message" } }`; a `409` on any call
means the session moved to a state that call no longer applies to (map it to
the `error` event with `code: "bad_state"` and re-bootstrap).

## Capture requirements

Matches what the Web SDK's own camera pipeline asks for (`frontend/src/lib/camera.ts`),
so extraction accuracy doesn't vary by platform:

| Capture | Format | Resolution | Size |
|---|---|---|---|
| Document front/back | JPEG (`FFD8FF` magic bytes — enforced server-side) | ideal 2560×1440, floor ~1280×720 | up to 8 MiB (`upload_max_bytes`) per frame |
| Selfie liveness burst | JPEG | reduced (host encodes for speed, not detail) | ~60 KB/frame typical, up to 64 frames per session |

### Capture quality gate

Every SDK pre-checks a frame before it spends an upload, using two cheap
signals measured on a 320 px analysis image — Laplacian variance for blur, the
ratio of pixels at or above luminance 245 for glare — the same pair the server
grader uses, so a client verdict means what a server verdict means.

The thresholds are **not** in your app build. `GET /j/session` returns them:

```json
"quality": { "blur_min": 180.0, "glare_max": 0.08 }
```

Reject a frame when `blur_variance < blur_min` or `glare_ratio > glare_max`,
and tell the applicant what to change — never the numbers (applicants never see
scores). They come from level config (`capture_blur_min`, `capture_glare_max`),
so an operator retunes capture for a level without shipping a release; a build
that hardcodes them silently ignores that retune. An API that does not send
`quality` is older than this contract: leave the gate open and let the server
decide, never substitute a guess.

The gate is deliberately loose — it only stops a clearly unreadable frame. The
server remains the source of truth for quality.

Selfie frames stream up as they're captured (`frame` index 0..63), not
batched at the end — start the PUT for a frame as soon as it's encoded.

## Events

Event names and payloads are copy-exact with the Web SDK
(`docs/integration.html`), so a customer's analytics code is portable across
platforms:

| Event | Fires when | Payload |
|---|---|---|
| `ready` | The SDK validated the token and rendered its first screen | `{ status }` |
| `step` | The applicant moved to a new screen (`welcome`, `capture`, `selfie`, `result`, …) — the set of names may grow | `{ name }` |
| `completed` | The journey reached a terminal state. UX signal only — the webhook + `GET /v1/sessions/{id}/result` remain the authoritative outcome | `{ status }` |
| `error` | `unavailable`: the token is missing, expired, or the session can't be loaded. Native SDKs own camera permission directly, so there is no `unsupported_browser` case | `{ code }` |

Payloads carry status strings only, never applicant data — same rule as the
Web SDK.
