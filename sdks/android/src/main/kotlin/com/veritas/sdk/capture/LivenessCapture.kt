package com.veritas.sdk.capture

import android.content.Context
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.util.Size
import android.view.OrientationEventListener
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import com.veritas.sdk.FaceResult
import com.veritas.sdk.JourneyClient
import com.veritas.sdk.JourneyException
import com.veritas.sdk.OfflineContinuationStage
import com.veritas.sdk.UploadDisposition
import java.io.IOException
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Selfie burst + active liveness, parity with the web journey's S6/S7 screens
 * (`frontend/src/routes/journey/Selfie.tsx`): a hold-still burst feeds passive
 * liveness and the face match, then the server answers with a randomized turn
 * prompt that has to be recorded as a second burst. A wrong or missing turn
 * comes back with corrective guidance and a fresh prompt until the server's
 * attempt cap decides.
 *
 * Burst shape, cadence and copy are the web journey's — a burst the server
 * scores one way in a browser has to score the same way here.
 *
 * Nothing touches disk: each frame lives in the array CameraX encoded it into
 * and is zeroed once its PUT is confirmed.
 */
class LivenessCapture(private val client: JourneyClient) {

    /** What the applicant should be doing right now — drive the UI off it. */
    enum class Phase { HOLD_STILL, TURN, CHECKING }

    private val loop: ExecutorService = Executors.newSingleThreadExecutor()
    private val shutter: ExecutorService = Executors.newSingleThreadExecutor()
    // Uploads run beside the capture loop, so a slow network stretches the
    // wait at the end instead of the burst itself (the turn must land on film).
    private val uploads: ExecutorService = Executors.newFixedThreadPool(2)
    private var imageCapture: ImageCapture? = null
    private var provider: ProcessCameraProvider? = null
    private var tilt: OrientationEventListener? = null

    /**
     * Front camera preview. [onUpright] reports whether the phone is held
     * roughly vertical — a tilted phone crops the face out of the guide and
     * skews the head turn, so the UI nudges before the burst is wasted.
     */
    fun bind(context: Context, owner: LifecycleOwner, previewView: PreviewView, onUpright: (Boolean) -> Unit = {}) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            val cameraProvider = future.get().also { provider = it }
            val preview = Preview.Builder().build().apply { setSurfaceProvider(previewView.surfaceProvider) }
            // Selfie frames are scored for a face, not read for detail: the
            // contract asks for "reduced" (~60 KB/frame), and a smaller frame
            // is a faster shutter, which is what keeps the burst on cadence.
            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MINIMIZE_LATENCY)
                .setResolutionSelector(
                    ResolutionSelector.Builder()
                        .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER))
                        .build()
                )
                .build()
                .also { imageCapture = it }

            cameraProvider.unbindAll()
            cameraProvider.bindToLifecycle(owner, CameraSelector.DEFAULT_FRONT_CAMERA, preview, capture)
            client.warmup()
        }, ContextCompat.getMainExecutor(context))

        tilt = object : OrientationEventListener(context) {
            private var last: Boolean? = null
            override fun onOrientationChanged(degrees: Int) {
                if (degrees == ORIENTATION_UNKNOWN) return
                val upright = degrees <= UPRIGHT_SLACK_DEG || degrees >= 360 - UPRIGHT_SLACK_DEG
                if (upright != last) {
                    last = upright
                    ContextCompat.getMainExecutor(context).execute { onUpright(upright) }
                }
            }
        }.apply { if (canDetectOrientation()) enable() }
    }

    /**
     * Run the whole liveness leg off the main thread. [onPhase] fires on the
     * main thread every time the applicant's job changes (the challenge carries
     * the prompt and, on a re-issue, why the last turn didn't count); [onResult]
     * gets the terminal verdict or the failure.
     */
    fun start(
        context: Context,
        initialFrameCount: Int = 0,
        initialChallenge: FaceResult.Challenge? = null,
        onPhase: (Phase, FaceResult.Challenge?) -> Unit,
        onResult: (Result<FaceResult.Done>) -> Unit,
    ) {
        val main = ContextCompat.getMainExecutor(context)
        loop.execute {
            val result = runCatching {
                run(
                    initialFrameCount = initialFrameCount,
                    initialChallenge = initialChallenge,
                    onPhase = { phase, challenge ->
                        // The turn cue has to land while the eyes are already
                        // moving off the screen, so it is a buzz, not text.
                        if (phase == Phase.TURN) vibrate(context, START_BUZZ_MS)
                        main.execute { onPhase(phase, challenge) }
                    },
                    burst = { count, base, turn -> shootBurst(context, count, base, turn) },
                )
            }
            main.execute { onResult(result) }
        }
    }

    /**
     * The challenge loop itself, camera-free so it can be driven by a test:
     * hold-still burst, score, and for every prompt that comes back, another
     * guided burst under it.
     */
    internal fun run(
        initialFrameCount: Int = 0,
        initialChallenge: FaceResult.Challenge? = null,
        onPhase: (Phase, FaceResult.Challenge?) -> Unit,
        burst: (count: Int, base: Int, turn: Boolean) -> Unit,
    ): FaceResult.Done {
        require(initialFrameCount in 0..MAX_SELFIE_FRAMES) { "Invalid persisted selfie frame count." }
        var sent = initialFrameCount
        var challenge = initialChallenge
        if (sent == 0) {
            onPhase(Phase.HOLD_STILL, null)
            burst(HOLD_FRAMES, sent, false)
            sent += HOLD_FRAMES
        }
        while (true) {
            val result = challenge ?: run {
                onPhase(Phase.CHECKING, null)
                client.face(sent)
            }
            challenge = null
            when (result) {
                is FaceResult.Done -> return result
                is FaceResult.Challenge -> {
                    // The server caps attempts; this only stops the frame index
                    // running past what /j/upload-url will accept.
                    if (sent + CHALLENGE_FRAMES > MAX_SELFIE_FRAMES) {
                        throw JourneyException("unavailable", "Liveness could not be completed.", 0)
                    }
                    onPhase(Phase.TURN, result)
                    burst(CHALLENGE_FRAMES, sent, true)
                    sent += CHALLENGE_FRAMES
                }
            }
        }
    }

    /** One burst: frames on a fixed cadence, each uploaded as it is taken. */
    private fun shootBurst(context: Context, count: Int, base: Int, turn: Boolean) {
        // Get-ready beat: the prompt has to be read and the head has to start
        // moving before recording, or the turn is half off the end of the burst.
        if (turn) Thread.sleep(CHALLENGE_LEAD_MS)
        val interval = if (turn) CHALLENGE_INTERVAL_MS else HOLD_INTERVAL_MS
        val pending = mutableListOf<Future<*>>()
        val queued = AtomicBoolean(false)
        for (i in 0 until count) {
            val started = System.currentTimeMillis()
            val frame = base + i
            val jpeg = shoot()
            pending += uploads.submit {
                try {
                    when (client.putOrQueue(
                        context,
                        "selfie",
                        jpeg,
                        frame = frame,
                        stage = OfflineContinuationStage.FACE,
                        frameCount = base + count,
                    )) {
                        is UploadDisposition.Queued -> queued.set(true)
                        UploadDisposition.Uploaded -> Unit
                    }
                } finally {
                    jpeg.fill(0)
                }
            }
            val wait = interval - (System.currentTimeMillis() - started)
            if (wait > 0) Thread.sleep(wait)
        }
        // Recording is over: the double buzz says "look back at the screen"
        // without needing eyes on it.
        if (turn) vibrate(context, DONE_BUZZ_MS)
        pending.forEach { it.get() }
        if (queued.get()) {
            throw JourneyException(
                "queued",
                "Selfie capture is queued until the network returns.",
                0,
            )
        }
    }

    /**
     * One frame. Camera warm-up hands back all-black frames (the web journey
     * saw a black frame 0 in every session's evidence), so a black frame is
     * re-grabbed rather than spent — that is the whole of frame selection: the
     * server grades everything else.
     */
    private fun shoot(): ByteArray {
        repeat(BLACK_RETRIES) {
            val jpeg = takePicture()
            if (!CaptureQuality.isBlack(jpeg)) return jpeg
            Thread.sleep(BLACK_RETRY_MS)
        }
        return takePicture()
    }

    private fun takePicture(): ByteArray {
        val capture = imageCapture ?: throw IllegalStateException("Camera not bound.")
        val out = ArrayBlockingQueue<Result<ByteArray>>(1)
        capture.takePicture(shutter, object : ImageCapture.OnImageCapturedCallback() {
            override fun onCaptureSuccess(image: ImageProxy) {
                out.put(runCatching {
                    try {
                        val buffer = image.planes[0].buffer
                        ByteArray(buffer.remaining()).also { buffer.get(it) }
                    } finally {
                        image.close()
                    }
                })
            }

            override fun onError(exception: ImageCaptureException) {
                out.put(Result.failure(exception))
            }
        })
        return (out.poll(SHUTTER_TIMEOUT_S, TimeUnit.SECONDS) ?: throw IOException("The camera did not respond.")).getOrThrow()
    }

    private fun vibrate(context: Context, pattern: LongArray) {
        val vibrator = context.getSystemService(Vibrator::class.java) ?: return
        if (!vibrator.hasVibrator()) return
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                vibrator.vibrate(VibrationEffect.createWaveform(pattern, -1))
            } else {
                @Suppress("DEPRECATION")
                vibrator.vibrate(pattern, -1)
            }
        }
    }

    fun release() {
        tilt?.disable()
        provider?.unbindAll()
        loop.shutdownNow()
        shutter.shutdown()
        uploads.shutdown()
    }

    companion object {
        /** ~6 frames over ~1.5 s: enough motion for passive liveness, and every
            frame costs a detect+PAD+embed server-side. Web SDK's numbers. */
        const val HOLD_FRAMES = 6
        const val HOLD_INTERVAL_MS = 250L

        /** Challenge burst: long enough for a brief turn-and-back. */
        const val CHALLENGE_FRAMES = 10
        const val CHALLENGE_INTERVAL_MS = 200L
        const val CHALLENGE_LEAD_MS = 900L

        /** `MAX_SELFIE_FRAMES` in app/pipeline.py — the frame index ceiling. */
        const val MAX_SELFIE_FRAMES = 64

        private const val BLACK_RETRIES = 3
        private const val BLACK_RETRY_MS = 150L
        private const val SHUTTER_TIMEOUT_S = 15L
        private const val UPRIGHT_SLACK_DEG = 30
        private val START_BUZZ_MS = longArrayOf(0, 80)
        private val DONE_BUZZ_MS = longArrayOf(0, 60, 60, 60)
    }
}

/** Applicant-facing prompt copy — copy-exact with the web journey. */
fun promptMessage(prompt: String): String = when (prompt) {
    "turn_left" -> "Turn your head to the LEFT"
    "turn_right" -> "Turn your head to the RIGHT"
    else -> "Follow the on-screen prompt"
}

/**
 * Corrective line for a re-issued prompt, or null for a first prompt / a reason
 * with no useful advice. Instructions only — never a score, never the server's
 * vocabulary (golden rule: applicants never see either).
 */
fun challengeGuidance(challenge: FaceResult.Challenge): String? {
    val direction = if (challenge.prompt == "turn_left") "left" else "right"
    return when (challenge.reason) {
        "wrong_direction" ->
            "You turned ${challenge.observed} but we asked for ${challenge.expected}. This time turn $direction."
        "no_turn" -> "We didn't see your head turn. Turn clearly to the $direction, then look back at the camera."
        "no_face" -> "We couldn't see your face. Keep it inside the circle in good light."
        "multiple_faces" -> "Make sure only you are in the frame."
        else -> null
    }
}
