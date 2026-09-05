# Veritas Android SDK

Native capture for the `/j/…` journey: CameraX preview with a document edge
guide, an on-device quality gate, a direct-to-GCS upload of the still, and the
selfie burst + active-liveness loop. The shared behavior contract is
[../README-contract.md](../README-contract.md).

```kotlin
val client = JourneyClient("https://api.example.com", sessionToken)
val boot = client.bootstrap()          // status, steps, and the capture policy
client.consent()

val capture = DocumentCapture(client, boot.quality)
capture.bind(context, lifecycleOwner, previewView) { quality ->
    overlay.quality = quality          // guide turns "ready" when the frame passes
    shutter.isEnabled = quality.ok
}

capture.captureAndUpload(context, kind = "doc-front", docType = "bd_nid_smart") { result ->
    result.onSuccess { q -> if (!q.ok) showRetake(qualityMessage(q.warnings)) }
}
```

## What the gate does

Laplacian variance for blur, saturated-pixel ratio for glare, on a 320 px
analysis image — the same arithmetic as the server grader and the Web SDK, so
the numbers compare. **The thresholds come from `GET /j/session`**, not from
this build: an operator retunes `capture_blur_min` / `capture_glare_max` on the
level and every installed app follows on its next session.

Preview frames are scored continuously (that is what drives the edge guide);
the still is scored again before it is uploaded, because a shutter press can
land on a blurrier frame than the one the guide approved.

## Selfie + liveness

```kotlin
val liveness = LivenessCapture(client)
liveness.bind(context, lifecycleOwner, previewView) { upright ->
    tiltHint.isVisible = !upright          // a tilted phone crops the face out
}

liveness.start(
    context,
    onPhase = { phase, challenge ->
        overlay.show(phase, challenge)     // oval guide, turn wash + chevron
        title.text = challenge?.let { promptMessage(it.prompt) } ?: "Hold still…"
        hint.text = challenge?.let { challengeGuidance(it) }
    },
    onResult = { it.onSuccess { done -> showResult(done.status) } },
)
```

Same shape as the web journey (`frontend/src/routes/journey/Selfie.tsx`): a
6-frame hold-still burst feeds passive liveness and the face match, then the
server answers `POST /j/face` with a randomized turn prompt that has to be
recorded as a 10-frame guided burst. A wrong or missing turn comes back as a
**fresh prompt with the reason attached** — `challengeGuidance()` turns that
into the corrective line — and the loop repeats until the server decides. Frame
indices are one continuous sequence across bursts (straight → turn), and each
frame's PUT starts as soon as it is encoded.

Cues the applicant gets while their eyes are off the screen: one buzz when
recording starts, a triple when the turn is captured. `FaceGuideOverlay`
pulses the oval while recording and holds still instead when the system
animator scale is 0 (Android's reduced-motion setting). Black warm-up frames
are re-grabbed rather than spent — that is all the frame selection there is;
the server grades everything else.

## Storage

Nothing is written to disk. The still exists only as the byte array CameraX
encoded it into, goes straight up the signed PUT, and is zeroed once the
upload is confirmed — so there is no purge step that can be missed, and no
image survives the process.

## Build and test

```sh
./gradlew build                       # library + JVM unit tests + lint (what CI runs)
./gradlew connectedDebugAndroidTest   # instrumented, needs an emulator or a device
```

The wrapper pins Gradle 8.9 (AGP 8.7 needs 8.9+), so CI, the crabbox box and
laptops all build with the same one — only the Android SDK has to be present.
`bash cbx.sh android <name>` runs the first line on the box. The second line
cannot run there: the box has no `/dev/kvm`, so no AVD boots (CLAUDE.md →
Mobile SDKs). Keep it on a machine with an emulator or a plugged-in device.

The instrumented suite runs against an in-process fake `/j/…` by default. Point
it at a stack to exercise the real thing end to end — `../scripts/android-e2e.sh`
wraps both modes and pulls the guide PNGs off the device afterwards:

```sh
./sdks/scripts/android-e2e.sh                                  # in-process fake
API_URL=http://10.0.2.2:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 \
  GCS_URL=http://10.0.2.2:4588 ./sdks/scripts/android-e2e.sh   # against `up full`
./sdks/scripts/android-e2e.sh --testlab                        # real devices, billed
```

`10.0.2.2` is the emulator's route to the host. `GCS_URL` is compose mode's GCP
emulator (`scripts/dev-local.sh up full`); with it the test reads the uploaded
object back out of the bucket. Every gradle command in this module needs JDK 21
or older, not just the emulator ones: Kotlin 1.9.24 cannot parse a 4-segment JDK
version, so `./gradlew build` on JDK 26 fails with `* What went wrong: 26.0.2.1`.
`gradle/gradle-daemon-jvm.properties` pins the daemon to 21 so that shows up as
a missing-JDK message instead of a mystery number.

### Offline queue and 2G path

`JourneyClient.putOrQueue` compresses the JPEG and persists it under the host
app's private, no-backup files when the signed-slot request or PUT is
unavailable. Upload metadata and bytes contain the session token, so they are
deliberately excluded from Android backup and removed after delivery or expiry;
the separate decision continuation remains until a terminal result.
`OfflineUploadWorker` uses WorkManager's `CONNECTED` constraint and exponential
backoff, and obtains a fresh upload slot after a process restart. Hosts should
consume `OfflineUploadQueue.consumeEvents()` after relaunch; an expired item
produces `VeritasEvent.Completed("expired")` and `requiresReinvite` so the host
can ask its backend for a fresh invite.

After WorkManager has delivered the pending uploads, construct a new queue and
resume `decisionContinuations` with its async `awaitDecision` helper. The
continuation remains in app-private no-backup storage when the bounded window
ends while the server is still processing, and is removed only after a terminal
status is observed. The helper returns only server terminal statuses; it never
treats a pending state as a decision.

Run the real device script with a booted AVD. Set
`VERITAS_ANDROID_PACKAGE` to include the host's offline force-stop/relaunch
steps and GSM/GPRS network profile:

```sh
VERITAS_ANDROID_PACKAGE=com.example.host \
  VERITAS_CAPTURE_COMMAND='your-host-capture-command' \
  VERITAS_DECISION_FILE=files/veritas-events.log \
  ../scripts/offline-queue-device-test.sh
```

## Maven Central

Released Android artifacts use the signed coordinate:

```kotlin
dependencies {
    implementation("com.veritas:veritas-sdk:0.1.0")
}
```

The `release` Maven publication and in-memory PGP signing hook live in
`build.gradle.kts`. A credential-free task-graph check is:

```sh
gradle publishReleasePublicationToMavenLocal --dry-run
```

A Central release job (none is wired yet) must provide `MAVEN_CENTRAL_USERNAME`,
`MAVEN_CENTRAL_PASSWORD`, `MAVEN_GPG_PRIVATE_KEY`, and
`MAVEN_GPG_PASSPHRASE` as CI secrets. The Gradle file reads those environment
variables only; it contains no fallback credentials. It uploads through
Central Portal's OSSRH Staging API at
`https://ossrh-staging-api.central.sonatype.com/service/local/staging/deploy/maven2/`.

Gradle's built-in `maven-publish` only sends the individual Maven files; it does
not make the deployment visible in the Central Publisher Portal. The same CI
job (and source IP) must therefore make the manual upload call after the
Gradle publish task completes:

```sh
MAVEN_CENTRAL_TOKEN="$(printf '%s:%s' "${MAVEN_CENTRAL_USERNAME}" "${MAVEN_CENTRAL_PASSWORD}" | base64 | tr -d '\n')"
curl --fail-with-body --request POST \
  --header "Authorization: Bearer ${MAVEN_CENTRAL_TOKEN}" \
  "https://ossrh-staging-api.central.sonatype.com/manual/upload/defaultRepository/${MAVEN_CENTRAL_NAMESPACE}"
```

Set `MAVEN_CENTRAL_NAMESPACE` to the namespace shown in Central Portal; do not
replace it with the project name unless that is the registered namespace.
