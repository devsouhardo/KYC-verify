package com.veritas.reactnative

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CameraCharacteristics
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.camera.view.PreviewView
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.veritas.sdk.Bootstrap
import com.veritas.sdk.FaceResult
import com.veritas.sdk.JourneyClient
import com.veritas.sdk.OfflineDecisionContinuation
import com.veritas.sdk.OfflineContinuationStage
import com.veritas.sdk.OfflineUploadQueue
import com.veritas.sdk.UploadDisposition
import com.veritas.sdk.capture.DocumentCapture
import com.veritas.sdk.capture.LivenessCapture
import com.veritas.sdk.capture.challengeGuidance
import com.veritas.sdk.capture.promptMessage
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors

/**
 * Minimal native host for the repository example. All camera and upload work
 * stays in the Android SDK's DocumentCapture/LivenessCapture; this class only
 * sequences those screens and translates milestones to RN events.
 */
class CaptureActivity : ComponentActivity() {
    private lateinit var client: JourneyClient
    private lateinit var bootstrap: Bootstrap
    private lateinit var module: VeritasReactModule
    private lateinit var root: FrameLayout
    private lateinit var preview: PreviewView
    private lateinit var title: TextView
    private lateinit var detail: TextView
    private lateinit var action: Button
    private val worker = Executors.newSingleThreadExecutor()
    private var document: DocumentCapture? = null
    private var liveness: LivenessCapture? = null
    private var docType = "bd_nid_smart"
    private var sides = listOf("doc-front")
    private var sideIndex = 0
    private var replayStage: OfflineContinuationStage? = null
    private var replayContinuation: OfflineDecisionContinuation? = null
    private var replayFrameCount = 0
    private var replayChallenge: FaceResult.Challenge? = null
    private var finished = false
    private val offlineQueue by lazy { OfflineUploadQueue(this) }

    companion object {
        private const val CAMERA_REQUEST = 70
        private const val EXTRA_SESSION = "veritas.capture.session"
        internal const val EXTRA_REPLAY_STAGE = "veritas.capture.replay.stage"
        internal const val EXTRA_REPLAY_KIND = "veritas.capture.replay.kind"
        internal const val EXTRA_REPLAY_FRAME = "veritas.capture.replay.frame"
        internal const val EXTRA_REPLAY_FRAME_COUNT = "veritas.capture.replay.frame-count"
        internal const val EXTRA_REPLAY_DOC_TYPE = "veritas.capture.replay.doc-type"
        internal const val EXTRA_REPLAY_CHALLENGE_PROMPT = "veritas.capture.replay.challenge.prompt"
        internal const val EXTRA_REPLAY_CHALLENGE_REASON = "veritas.capture.replay.challenge.reason"
        internal const val EXTRA_REPLAY_CHALLENGE_OBSERVED = "veritas.capture.replay.challenge.observed"
        internal const val EXTRA_REPLAY_CHALLENGE_EXPECTED = "veritas.capture.replay.challenge.expected"
        private var pending: Pending? = null

        private data class Pending(
            val client: JourneyClient,
            val bootstrap: Bootstrap,
            val module: VeritasReactModule,
        )

        fun launch(
            activity: Activity,
            client: JourneyClient,
            bootstrap: Bootstrap,
            module: VeritasReactModule,
            continuation: OfflineDecisionContinuation? = null,
            faceChallenge: FaceResult.Challenge? = null,
        ) {
            pending = Pending(client, bootstrap, module)
            activity.startActivity(intent(activity, continuation, faceChallenge))
        }

        internal fun intent(
            context: Context,
            continuation: OfflineDecisionContinuation? = null,
            faceChallenge: FaceResult.Challenge? = null,
        ): Intent =
            Intent(context, CaptureActivity::class.java)
                .putExtra(EXTRA_SESSION, true)
                .apply {
                    continuation ?: return@apply
                    putExtra(EXTRA_REPLAY_STAGE, continuation.stage.wireValue)
                    putExtra(EXTRA_REPLAY_KIND, continuation.kind)
                    putExtra(EXTRA_REPLAY_FRAME, continuation.frame)
                    putExtra(EXTRA_REPLAY_FRAME_COUNT, continuation.frameCount ?: continuation.frame)
                    putExtra(EXTRA_REPLAY_DOC_TYPE, continuation.docType)
                    faceChallenge?.let {
                        putExtra(EXTRA_REPLAY_CHALLENGE_PROMPT, it.prompt)
                        putExtra(EXTRA_REPLAY_CHALLENGE_REASON, it.reason)
                        putExtra(EXTRA_REPLAY_CHALLENGE_OBSERVED, it.observed)
                        putExtra(EXTRA_REPLAY_CHALLENGE_EXPECTED, it.expected)
                    }
                }

        internal fun nextDocumentIndex(kind: String?, sides: List<String>): Int {
            val captured = sides.indexOf(kind)
            return if (captured >= 0) captured + 1 else 0
        }
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val item = pending ?: run { finish(); return }
        pending = null
        client = item.client
        bootstrap = item.bootstrap
        module = item.module
        replayStage = intent.getStringExtra(EXTRA_REPLAY_STAGE)?.let { OfflineContinuationStage.fromWire(it) }
        replayFrameCount = intent.getIntExtra(EXTRA_REPLAY_FRAME_COUNT, intent.getIntExtra(EXTRA_REPLAY_FRAME, 0))
        replayChallenge = intent.getStringExtra(EXTRA_REPLAY_CHALLENGE_PROMPT)?.let {
            FaceResult.Challenge(
                prompt = it,
                reason = intent.getStringExtra(EXTRA_REPLAY_CHALLENGE_REASON),
                observed = intent.getStringExtra(EXTRA_REPLAY_CHALLENGE_OBSERVED),
                expected = intent.getStringExtra(EXTRA_REPLAY_CHALLENGE_EXPECTED),
            )
        }
        docType = intent.getStringExtra(EXTRA_REPLAY_DOC_TYPE)
            ?: bootstrap.documents.firstOrNull()
            ?: "bd_nid_smart"
        replayContinuation = replayStage?.let { stage ->
            OfflineDecisionContinuation(
                baseUrl = client.baseUrl,
                token = client.token,
                stage = stage,
                kind = intent.getStringExtra(EXTRA_REPLAY_KIND),
                frame = intent.getIntExtra(EXTRA_REPLAY_FRAME, 0),
                frameCount = replayFrameCount.takeIf { it > 0 },
                docType = docType,
            )
        }
        sides = if (docType == "passport") listOf("doc-front") else listOf("doc-front", "doc-back")
        if (replayStage == OfflineContinuationStage.DOCUMENT) {
            sideIndex = nextDocumentIndex(intent.getStringExtra(EXTRA_REPLAY_KIND), sides)
        }
        buildView()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.CAMERA), CAMERA_REQUEST)
        } else {
            beginAtPersistedStage()
        }
    }

    override fun onRequestPermissionsResult(request: Int, permissions: Array<String>, results: IntArray) {
        super.onRequestPermissionsResult(request, permissions, results)
        if (request == CAMERA_REQUEST && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) beginAtPersistedStage()
        else showError("Camera permission is required for the native capture flow.")
    }

    private fun beginAtPersistedStage() {
        when (replayStage) {
            OfflineContinuationStage.DOCUMENT -> if (sideIndex < sides.size) showDocument() else extractAndConfirm()
            OfflineContinuationStage.CONFIRM -> confirmAndShowLiveness()
            OfflineContinuationStage.FACE -> showLiveness()
            OfflineContinuationStage.EXTRACT -> extractAndConfirm()
            OfflineContinuationStage.DECISION -> showError("The verification decision is still pending.")
            null -> beginConsent()
        }
    }

    private fun buildView() {
        root = FrameLayout(this).apply { setBackgroundColor(Color.rgb(16, 21, 16)) }
        preview = PreviewView(this).apply {
            scaleType = PreviewView.ScaleType.FILL_CENTER
            visibility = View.GONE
        }
        root.addView(preview, FrameLayout.LayoutParams(-1, -1))
        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(28, 42, 28, 28)
            setBackgroundColor(Color.argb(205, 16, 21, 16))
        }
        title = TextView(this).apply { setTextColor(Color.rgb(231, 244, 223)); textSize = 24f }
        detail = TextView(this).apply { setTextColor(Color.rgb(169, 187, 158)); textSize = 15f; setPadding(0, 12, 0, 16) }
        action = Button(this).apply { setTextColor(Color.WHITE) }
        panel.addView(title)
        panel.addView(detail)
        panel.addView(action)
        root.addView(panel, FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        setContentView(root)
    }

    private fun beginConsent() {
        title.text = "Consent"
        detail.text = "Your consent starts the sandbox verification."
        action.text = "Continue"
        action.isEnabled = true
        action.setOnClickListener {
            action.isEnabled = false
            module.emitStep("consent")
            worker.execute {
                try {
                    client.consent()
                    runOnUiThread { showDocument() }
                } catch (error: Exception) {
                    runOnUiThread { showError(error.message ?: "Consent failed") }
                }
            }
        }
    }

    private fun showDocument() {
        preview.visibility = View.VISIBLE
        action.visibility = View.VISIBLE
        title.text = if (sideIndex == 0) "Capture document front" else "Capture document back"
        detail.text = "Place the $docType inside the guide, then capture the ${sides[sideIndex]} side."
        action.text = "Capture ${if (sideIndex == 0) "front" else "back"}"
        action.isEnabled = true
        // Step names stay in the Web SDK's route vocabulary (see the package
        // README): a host's analytics keyed on "capture"/"selfie" keeps working
        // when the same customer moves from the web journey to this bridge.
        module.emitStep("capture")
        document?.release()
        document = DocumentCapture(client, bootstrap.quality).also { capture ->
            capture.bind(this, this, preview) { quality ->
                if (quality.ok) detail.text = "Document framed and ready."
            }
        }
        action.setOnClickListener { captureDocument() }
    }

    private fun captureDocument() {
        action.isEnabled = false
        val kind = sides[sideIndex]
        document?.captureAndUpload(
            this,
            kind = kind,
            docType = docType,
            continuationStage = if (sideIndex + 1 < sides.size) OfflineContinuationStage.DOCUMENT else OfflineContinuationStage.EXTRACT,
        ) { result ->
            result.onSuccess { quality ->
                if (!quality.ok) {
                    detail.text = "The emulator camera did not pass the quality gate. Use the local sandbox fixture to continue."
                    action.text = "Use sandbox fixture"
                    action.isEnabled = true
                    action.setOnClickListener { uploadDocumentFixture(kind) }
                } else if (offlineQueue.pendingCount() > 0) {
                    showQueued()
                } else {
                    advanceAfterDocument(kind)
                    sideIndex += 1
                    if (sideIndex < sides.size) showDocument() else extractAndConfirm()
                }
            }.onFailure {
                detail.text = "Capture failed: ${it.message ?: "try again"}. Use the sandbox fixture if this emulator has no camera."
                action.text = "Use sandbox fixture"
                action.isEnabled = true
                action.setOnClickListener { uploadDocumentFixture(kind) }
            }
        } ?: run {
            detail.text = "Camera is unavailable. Use the sandbox fixture below."
            action.text = "Use sandbox fixture"
            action.isEnabled = true
            action.setOnClickListener { uploadDocumentFixture(kind) }
        }
    }

    private fun showQueued() {
        title.text = "Upload queued"
        detail.text = "Your capture is safely stored and will resume when the network returns."
        action.visibility = View.VISIBLE
        action.text = "Close"
        action.isEnabled = true
        action.setOnClickListener { finish() }
    }

    private fun uploadDocumentFixture(kind: String) {
        action.isEnabled = false
        worker.execute {
            try {
                val disposition = client.putOrQueue(
                    this@CaptureActivity,
                    kind,
                    fixtureJpeg(kind),
                    docType = docType,
                    stage = if (sideIndex + 1 < sides.size) OfflineContinuationStage.DOCUMENT else OfflineContinuationStage.EXTRACT,
                )
                runOnUiThread {
                    if (disposition is UploadDisposition.Queued) showQueued()
                    else {
                        advanceAfterDocument(kind)
                        sideIndex += 1
                        if (sideIndex < sides.size) showDocument() else extractAndConfirm()
                    }
                }
            } catch (error: Exception) {
                runOnUiThread { showError(error.message ?: "Document upload failed") }
            }
        }
    }

    private fun extractAndConfirm() {
        preview.visibility = View.GONE
        title.text = "Reading your document"
        detail.text = "Upload complete. Extracting fields, then confirming them."
        action.visibility = View.GONE
        module.emitStep("extracting")
        worker.execute {
            try {
                val extracted = client.extract()
                val status = extracted.optString("status")
                if (status == "face_pending") {
                    module.emitStep("confirm")
                    client.confirm()
                    advanceReplay(OfflineContinuationStage.FACE)
                    runOnUiThread { showLiveness() }
                } else {
                    runOnUiThread { complete(status.ifEmpty { "review" }) }
                }
            } catch (error: Exception) {
                runOnUiThread { showError(error.message ?: "Document extraction failed") }
            }
        }
    }

    private fun confirmAndShowLiveness() {
        preview.visibility = View.GONE
        title.text = "Confirming your document"
        detail.text = "Your uploaded document is ready. Continuing to selfie liveness."
        action.visibility = View.GONE
        module.emitStep("confirm")
        worker.execute {
            try {
                client.confirm()
                advanceReplay(OfflineContinuationStage.FACE)
                runOnUiThread { showLiveness() }
            } catch (error: Exception) {
                runOnUiThread { showError(error.message ?: "Document confirmation failed") }
            }
        }
    }

    private fun showLiveness() {
        preview.visibility = View.VISIBLE
        title.text = "Selfie liveness"
        detail.text = replayChallenge?.let {
            promptMessage(it.prompt) + (challengeGuidance(it)?.let { guidance -> "\n$guidance" } ?: "")
        } ?: "Keep your face in the oval and follow the turn prompt."
        action.visibility = View.VISIBLE
        action.text = if (replayChallenge == null) "Start selfie" else "Continue selfie challenge"
        action.isEnabled = true
        module.emitStep("selfie")
        liveness?.release()
        if (hasCamera()) {
            liveness = LivenessCapture(client).also { capture -> capture.bind(this, this, preview) }
            action.setOnClickListener { startLiveness() }
        } else {
            liveness = null
            showFixtureLiveness("This emulator has no front camera.")
        }
    }

    private fun startLiveness() {
        action.isEnabled = false
        val capture = liveness ?: return
        capture.start(
            this,
            initialFrameCount = replayFrameCount,
            initialChallenge = replayChallenge,
            onPhase = { phase, challenge ->
            detail.text = when {
                challenge != null -> promptMessage(challenge.prompt) + (challengeGuidance(challenge)?.let { "\n$it" } ?: "")
                phase == LivenessCapture.Phase.HOLD_STILL -> "Hold still…"
                phase == LivenessCapture.Phase.CHECKING -> "Checking…"
                else -> "Follow the prompt…"
            }
        }) { result ->
            result.onSuccess {
                if (offlineQueue.pendingCount() > 0) showQueued() else complete(it.status)
            }.onFailure {
                if (offlineQueue.pendingCount() > 0) showQueued()
                else showFixtureLiveness(it.message ?: "Camera unavailable")
            }
        }
    }

    /** Simulators often expose no camera device; local sandbox still exercises
     * the same token/upload/face protocol while the native screen explains the
     * fallback. Physical devices always take the camera path above. */
    private fun showFixtureLiveness(reason: String) {
        detail.text = "$reason\nUse the local sandbox selfie fixture to continue."
        action.text = "Use sandbox selfie"
        action.isEnabled = true
        action.setOnClickListener { uploadFixtureLiveness() }
    }

    private fun uploadFixtureLiveness() {
        action.isEnabled = false
        worker.execute {
            try {
                var sent = replayFrameCount
                var queued = false
                if (sent == 0) {
                    repeat(LivenessCapture.HOLD_FRAMES) { frame ->
                        if (client.putOrQueue(
                            this@CaptureActivity,
                            "selfie",
                            fixtureJpeg("selfie-$frame"),
                            frame = frame,
                            stage = OfflineContinuationStage.FACE,
                            frameCount = LivenessCapture.HOLD_FRAMES,
                        ) is UploadDisposition.Queued) queued = true
                        sent += 1
                    }
                }
                if (queued) {
                    runOnUiThread { showQueued() }
                    return@execute
                }
                var result: FaceResult = replayChallenge ?: client.face(sent)
                while (result is FaceResult.Challenge) {
                    repeat(LivenessCapture.CHALLENGE_FRAMES) { frame ->
                        if (client.putOrQueue(
                            this@CaptureActivity,
                            "selfie",
                            fixtureJpeg("selfie-${sent + frame}"),
                            frame = sent + frame,
                            stage = OfflineContinuationStage.FACE,
                            frameCount = sent + LivenessCapture.CHALLENGE_FRAMES,
                        ) is UploadDisposition.Queued) queued = true
                    }
                    sent += LivenessCapture.CHALLENGE_FRAMES
                    if (queued) {
                        runOnUiThread { showQueued() }
                        return@execute
                    }
                    result = client.face(sent)
                }
                val done = result as FaceResult.Done
                runOnUiThread { complete(done.status) }
            } catch (error: Exception) {
                runOnUiThread { showError(error.message ?: "Selfie upload failed") }
            }
        }
    }

    private fun complete(status: String) {
        if (finished) return
        finished = true
        title.text = if (status == "approved") "Verified" else "Verification complete"
        detail.text = "Sandbox decision: $status"
        action.visibility = View.VISIBLE
        action.text = "Done"
        action.isEnabled = true
        action.setOnClickListener { finish() }
        module.emitStep("result")
        replayContinuation?.let { continuation ->
            offlineQueue.finishHostOperation(continuation, status)
            offlineQueue.consumeEvents()
            replayContinuation = null
        }
        module.emitCompleted(status)
    }

    private fun advanceAfterDocument(kind: String) {
        val nextIndex = sideIndex + 1
        advanceReplay(
            if (nextIndex < sides.size) OfflineContinuationStage.DOCUMENT else OfflineContinuationStage.EXTRACT,
            kind = kind,
        )
    }

    private fun advanceReplay(stage: OfflineContinuationStage, kind: String? = replayContinuation?.kind) {
        replayContinuation = replayContinuation?.let {
            offlineQueue.advanceHostOperation(it, stage, kind = kind)
        }
        replayStage = replayContinuation?.stage
    }

    private fun showError(message: String) {
        title.text = "Verification unavailable"
        detail.text = message
        action.visibility = View.VISIBLE
        action.text = "Close"
        action.isEnabled = true
        action.setOnClickListener { module.emitError("unavailable"); finish() }
    }

    private fun fixtureJpeg(label: String): ByteArray {
        val bitmap = Bitmap.createBitmap(900, 600, Bitmap.Config.RGB_565)
        Canvas(bitmap).apply {
            drawColor(Color.rgb(232, 244, 242))
            val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(10, 106, 94); textSize = 42f }
            drawText("VERITAS SANDBOX", 80f, 180f, paint)
            paint.textSize = 30f
            drawText(label, 80f, 250f, paint)
            drawText("Synthetic local capture", 80f, 315f, paint)
        }
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it); bitmap.recycle() }.toByteArray()
    }

    private fun hasCamera(): Boolean = runCatching {
        val manager = getSystemService(CameraManager::class.java) ?: return false
        manager.cameraIdList.any { id ->
            manager.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING) ==
                CameraCharacteristics.LENS_FACING_FRONT
        }
    }.getOrDefault(false)

    override fun onDestroy() {
        document?.release()
        liveness?.release()
        worker.shutdownNow()
        super.onDestroy()
    }
}
