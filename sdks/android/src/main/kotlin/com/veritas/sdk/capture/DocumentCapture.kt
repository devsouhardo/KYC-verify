package com.veritas.sdk.capture

import android.content.Context
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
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
import android.util.Size
import com.veritas.sdk.JourneyClient
import com.veritas.sdk.OfflineContinuationStage
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * Document capture: CameraX preview with an edge guide, the quality gate on
 * every analysed frame, and a direct-to-GCS upload of the still.
 *
 * Nothing is ever written to disk. The still lives in the byte array it was
 * encoded into, goes straight up the signed PUT, and is zeroed the moment the
 * upload is confirmed — so "purge after upload" is not a cleanup step that can
 * be missed, there is nothing to purge (see docs/privacy.html).
 */
class DocumentCapture(
    private val client: JourneyClient,
    /** From `GET /j/session`. Null (an API that does not publish one) leaves the gate open. */
    private val policy: QualityPolicy?,
) {
    private val analysisExecutor: ExecutorService = Executors.newSingleThreadExecutor()
    private var imageCapture: ImageCapture? = null
    private var provider: ProcessCameraProvider? = null

    /** The most recent verdict from the preview stream; the shutter uses it. */
    @Volatile
    var latest: Quality? = null
        private set

    /**
     * Bind preview + analysis to the lifecycle. [onQuality] fires on the main
     * thread for every analysed frame — drive the edge guide and the shutter's
     * enabled state off it.
     */
    fun bind(context: Context, owner: LifecycleOwner, previewView: PreviewView, onQuality: (Quality) -> Unit) {
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            val cameraProvider = future.get().also { provider = it }
            val preview = Preview.Builder().build().apply { setSurfaceProvider(previewView.surfaceProvider) }
            val analysis = ImageAnalysis.Builder()
                .setResolutionSelector(
                    ResolutionSelector.Builder()
                        .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                        .build()
                )
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .build()
            analysis.setAnalyzer(analysisExecutor) { image ->
                try {
                    measure(image)?.let { quality ->
                        latest = quality
                        ContextCompat.getMainExecutor(context).execute { onQuality(quality) }
                    }
                } finally {
                    image.close()
                }
            }
            // Document detail is what extraction needs: ask for the contract's
            // ideal (2560x1440) and let CameraX fall back toward it.
            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MINIMIZE_LATENCY)
                .setResolutionSelector(
                    ResolutionSelector.Builder()
                        .setResolutionStrategy(ResolutionStrategy(Size(2560, 1440), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                        .build()
                )
                .build()
                .also { imageCapture = it }

            cameraProvider.unbindAll()
            cameraProvider.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis, capture)
            client.warmup()
        }, ContextCompat.getMainExecutor(context))
    }

    /** Score one analysis frame's luma plane; null for a format without one. */
    fun measure(image: ImageProxy): Quality? {
        val gate = policy ?: return null
        val plane = image.planes.firstOrNull() ?: return null
        val buffer = plane.buffer
        val bytes = ByteArray(buffer.remaining()).also { buffer.get(it) }
        return CaptureQuality.measureLuma(bytes, image.width, image.height, plane.rowStride, gate)
    }

    /**
     * Take the still, re-gate it (a shutter press can land on a blurrier frame
     * than the one the guide approved), and upload it. [onResult] gets the
     * verdict: a rejected capture never leaves the device.
     */
    fun captureAndUpload(
        context: Context,
        kind: String,
        docType: String? = null,
        corners: List<Pair<Float, Float>>? = null,
        continuationStage: OfflineContinuationStage = OfflineContinuationStage.EXTRACT,
        onResult: (Result<Quality>) -> Unit,
    ) {
        val capture = imageCapture ?: return onResult(Result.failure(IllegalStateException("Camera not bound.")))
        val main = ContextCompat.getMainExecutor(context)
        capture.takePicture(analysisExecutor, object : ImageCapture.OnImageCapturedCallback() {
            override fun onCaptureSuccess(image: ImageProxy) {
                val jpeg = try {
                    val buffer = image.planes[0].buffer
                    ByteArray(buffer.remaining()).also { buffer.get(it) }
                } finally {
                    image.close()
                }
                val result = runCatching { uploadOrQueue(context, kind, jpeg, docType, corners, continuationStage) }
                main.execute { onResult(result) }
            }

            override fun onError(exception: ImageCaptureException) {
                main.execute { onResult(Result.failure(exception)) }
            }
        })
    }

    /** Gate the encoded still, PUT it, then zero the buffer. */
    internal fun upload(kind: String, jpeg: ByteArray, docType: String?, corners: List<Pair<Float, Float>>?): Quality {
        val quality = policy?.let { CaptureQuality.measureJpeg(jpeg, it) } ?: Quality(0.0, 0.0, emptyList())
        if (!quality.ok) return quality
        try {
            client.put(client.uploadSlot(kind, docType = docType, corners = corners), UploadCompression.jpeg(jpeg, kind))
        } finally {
            jpeg.fill(0)
        }
        return quality
    }

    /** Camera capture path: network failures become durable WorkManager jobs. */
    private fun uploadOrQueue(
        context: Context,
        kind: String,
        jpeg: ByteArray,
        docType: String?,
        corners: List<Pair<Float, Float>>?,
        continuationStage: OfflineContinuationStage,
    ): Quality {
        val quality = policy?.let { CaptureQuality.measureJpeg(jpeg, it) } ?: Quality(0.0, 0.0, emptyList())
        if (!quality.ok) {
            jpeg.fill(0)
            return quality
        }
        try {
            client.putOrQueue(context, kind, jpeg, docType = docType, corners = corners, stage = continuationStage)
        } finally {
            jpeg.fill(0)
        }
        return quality
    }

    fun release() {
        provider?.unbindAll()
        analysisExecutor.shutdown()
    }
}
