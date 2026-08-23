package com.veritas.sdk.capture

import android.graphics.BitmapFactory

/**
 * The on-device capture gate. Same two cheap signals as the server grader and
 * the Web SDK (`frontend/src/lib/image-quality.ts`) — Laplacian variance for
 * blur, saturated-pixel ratio for glare, measured on a small analysis image —
 * so a frame this rejects is a frame the server would have rejected, and the
 * numbers mean the same thing on every platform.
 *
 * ponytail: plain Kotlin instead of ML Kit / OpenCV-mobile. Threshold parity
 * with the server is the whole point of the gate, and only the same arithmetic
 * gives it; a second vision runtime would produce its own scale for ~15 lines
 * of math. Swap in OpenCV only if a richer signal (skew, edge bleed) is wanted.
 */
object CaptureQuality {
    /** Keeps the pre-check cheap on mobile CPUs — and matches the Web SDK's. */
    const val ANALYSIS_MAX_SIDE = 320

    /** Luminance at or above this counts as blown out. */
    private const val BRIGHT = 245

    fun score(blurVariance: Double, glareRatio: Double, policy: QualityPolicy): Quality {
        val warnings = buildList {
            if (blurVariance < policy.blurMin) add(QualityWarning.BLUR)
            if (glareRatio > policy.glareMax) add(QualityWarning.GLARE)
        }
        return Quality(blurVariance, glareRatio, warnings)
    }

    /**
     * Measure the Y (luma) plane of a camera frame. YUV_420_888 hands luma over
     * as one byte per pixel with a row stride that may exceed the width, which
     * is why the stride is a parameter rather than assumed.
     *
     * Frames smaller than 3px a side carry no Laplacian, so they score 0 and the
     * caller sees a blur warning — the safe direction for a gate.
     */
    fun measureLuma(luma: ByteArray, width: Int, height: Int, rowStride: Int, policy: QualityPolicy): Quality {
        val scale = minOf(1.0, ANALYSIS_MAX_SIDE.toDouble() / maxOf(width, height))
        val w = maxOf(1, Math.round(width * scale).toInt())
        val h = maxOf(1, Math.round(height * scale).toInt())

        // Nearest-neighbour into the analysis buffer: the signals are statistical,
        // a box filter would only cost cycles and soften the blur measurement.
        val gray = FloatArray(w * h)
        var bright = 0
        for (y in 0 until h) {
            val srcRow = (y * height / h).coerceAtMost(height - 1) * rowStride
            for (x in 0 until w) {
                val v = (luma[srcRow + (x * width / w).coerceAtMost(width - 1)].toInt() and 0xFF).toFloat()
                gray[y * w + x] = v
                if (v >= BRIGHT) bright++
            }
        }

        // 4-neighbour Laplacian; the variance is translation-invariant, so no
        // scene-brightness constant has to be guessed at.
        var sum = 0.0
        var sumSquares = 0.0
        var count = 0
        for (y in 1 until h - 1) {
            val row = y * w
            for (x in 1 until w - 1) {
                val lap = 4 * gray[row + x] - gray[row + x - 1] - gray[row + x + 1] -
                    gray[row - w + x] - gray[row + w + x]
                sum += lap
                sumSquares += lap.toDouble() * lap
                count++
            }
        }
        val mean = if (count > 0) sum / count else 0.0
        val variance = if (count > 0) maxOf(0.0, sumSquares / count - mean * mean) else 0.0
        return score(variance, bright.toDouble() / gray.size, policy)
    }

    /** Decode just far enough to score: the analysis size, never a full bitmap. */
    fun measureJpeg(jpeg: ByteArray, policy: QualityPolicy): Quality {
        val (luma, w, h) = decodeLuma(jpeg, ANALYSIS_MAX_SIDE)
            ?: return Quality(0.0, 0.0, listOf(QualityWarning.BLUR))
        return measureLuma(luma, w, h, w, policy)
    }

    /**
     * A frame the camera handed back before it woke up: mean luminance under
     * 10 on a 16 px decode, the Web SDK's `isBlackFrame` test to the number.
     * Undecodable counts as black — the caller's answer is "grab another one".
     */
    fun isBlack(jpeg: ByteArray): Boolean {
        val (luma, _, _) = decodeLuma(jpeg, 16) ?: return true
        return luma.sumOf { it.toInt() and 0xFF }.toDouble() / luma.size < 10
    }

    /** Luma plane of a downscaled decode: (bytes, width, height), row stride = width. */
    private fun decodeLuma(jpeg: ByteArray, maxSide: Int): Triple<ByteArray, Int, Int>? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, bounds)
        if (bounds.outWidth <= 0) return null
        val sample = generateSequence(1) { it * 2 }.first { maxOf(bounds.outWidth, bounds.outHeight) / it <= maxSide }
        val bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: return null
        val pixels = IntArray(bitmap.width * bitmap.height)
        bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
        val luma = ByteArray(pixels.size) { i ->
            val p = pixels[i]
            val v = 0.299 * ((p shr 16) and 0xFF) + 0.587 * ((p shr 8) and 0xFF) + 0.114 * (p and 0xFF)
            v.toInt().coerceIn(0, 255).toByte()
        }
        val (w, h) = bitmap.width to bitmap.height
        bitmap.recycle()
        return Triple(luma, w, h)
    }
}

/** Fetched from `GET /j/session`, never baked into the app — see [com.veritas.sdk.JourneyClient]. */
data class QualityPolicy(val blurMin: Double, val glareMax: Double)

enum class QualityWarning { BLUR, GLARE }

data class Quality(val blurVariance: Double, val glareRatio: Double, val warnings: List<QualityWarning>) {
    val ok: Boolean get() = warnings.isEmpty()
}

/** Applicant-facing wording — no scores, no system vocabulary (golden rule). */
fun qualityMessage(warnings: List<QualityWarning>): String = when {
    warnings.containsAll(listOf(QualityWarning.BLUR, QualityWarning.GLARE)) ->
        "This photo is blurry and has too much glare. Hold still and move away from bright reflections, then retake it."
    warnings.contains(QualityWarning.BLUR) -> "This photo looks blurry. Hold still and retake it in good light."
    warnings.contains(QualityWarning.GLARE) -> "There is too much glare on this photo. Move away from bright reflections and retake it."
    else -> ""
}
