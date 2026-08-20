package com.veritas.sdk

import com.veritas.sdk.capture.CaptureQuality
import com.veritas.sdk.capture.QualityPolicy
import com.veritas.sdk.capture.QualityWarning
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The gate's arithmetic — no camera, no Android. */
class CaptureQualityTest {
    private val policy = QualityPolicy(blurMin = 180.0, glareMax = 0.08)

    @Test
    fun sharpFrameAccepted() {
        val q = CaptureQuality.measureLuma(Frames.sharp(), Frames.W, Frames.H, Frames.W, policy)
        assertTrue(q.ok, "sharp frame should pass, was $q")
        assertTrue(q.blurVariance > policy.blurMin)
    }

    @Test
    fun blurredFrameRejected() {
        val q = CaptureQuality.measureLuma(Frames.blurred(), Frames.W, Frames.H, Frames.W, policy)
        assertFalse(q.ok)
        assertEquals(listOf(QualityWarning.BLUR), q.warnings)
    }

    @Test
    fun glaredFrameRejected() {
        val q = CaptureQuality.measureLuma(Frames.glared(), Frames.W, Frames.H, Frames.W, policy)
        assertTrue(q.warnings.contains(QualityWarning.GLARE), "expected glare, was $q")
    }

    /** The same frame flips verdict when the server moves the threshold. */
    @Test
    fun verdictFollowsThePolicy() {
        val frame = Frames.sharp()
        val loose = CaptureQuality.measureLuma(frame, Frames.W, Frames.H, Frames.W, policy)
        val strict = CaptureQuality.measureLuma(frame, Frames.W, Frames.H, Frames.W, QualityPolicy(loose.blurVariance + 1, 0.08))
        assertTrue(loose.ok)
        assertFalse(strict.ok)
    }

    /** Row stride wider than the image (the common YUV_420_888 case). */
    @Test
    fun paddedRowsAreNotReadAsPixels() {
        val stride = Frames.W + 32
        val padded = ByteArray(stride * Frames.H)
        val sharp = Frames.sharp()
        for (y in 0 until Frames.H) System.arraycopy(sharp, y * Frames.W, padded, y * stride, Frames.W)
        val q = CaptureQuality.measureLuma(padded, Frames.W, Frames.H, stride, policy)
        val direct = CaptureQuality.measureLuma(sharp, Frames.W, Frames.H, Frames.W, policy)
        assertEquals(direct.blurVariance, q.blurVariance)
    }
}

/** Synthetic luma planes standing in for the three cases the gate exists for. */
object Frames {
    const val W = 640
    const val H = 480

    /** Fine checkerboard: maximum high-frequency detail, like printed text. */
    fun sharp() = ByteArray(W * H) { i -> if (((i % W) / 2 + (i / W) / 2) % 2 == 0) 20.toByte() else 220.toByte() }

    /** A smooth gradient: no edges anywhere, which is what out-of-focus looks like. */
    fun blurred() = ByteArray(W * H) { i -> (60 + (i % W) * 100 / W).toByte() }

    /** Sharp, but a fifth of the frame is blown out by a reflection. */
    fun glared(): ByteArray {
        val frame = sharp()
        for (y in 0 until H / 5) for (x in 0 until W) frame[y * W + x] = 255.toByte()
        return frame
    }
}
