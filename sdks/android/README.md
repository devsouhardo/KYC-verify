# Veritas Android SDK

Native document capture for the `/j/…` journey: CameraX preview with a
document edge guide, an on-device quality gate, and a direct-to-GCS upload of
the still. The shared behavior contract is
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

## Storage

Nothing is written to disk. The still exists only as the byte array CameraX
encoded it into, goes straight up the signed PUT, and is zeroed once the
upload is confirmed — so there is no purge step that can be missed, and no
image survives the process.

## Build and test

```sh
gradle build                       # library + JVM unit tests (what CI runs)
gradle connectedDebugAndroidTest   # instrumented, needs a running emulator
```

The instrumented suite runs against an in-process fake `/j/…` by default. Point
it at a stack to exercise the real thing end to end:

```sh
gradle connectedDebugAndroidTest \
  -Pandroid.testInstrumentationRunnerArguments.apiUrl=http://10.0.2.2:8000 \
  -Pandroid.testInstrumentationRunnerArguments.apiKey=vk_test_localdevlocaldevlocal000 \
  -Pandroid.testInstrumentationRunnerArguments.gcsUrl=http://10.0.2.2:8300
```

`10.0.2.2` is the emulator's route to the host. `gcsUrl` is compose mode's
fake GCS (`scripts/dev-local.sh up full`); with it the test reads the uploaded
object back out of the bucket. Emulators need JDK 21 or older — AGP does not
run on newer JDKs.
