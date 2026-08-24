package com.veritas.sdk.capture

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import java.io.ByteArrayOutputStream

/** JPEG encoding policy used by the low-bandwidth upload path. */
object UploadCompression {
    private const val DOCUMENT_QUALITY = 78
    private const val SELFIE_QUALITY = 55

    /**
     * Re-encode a camera JPEG before it spends network bytes. If a host passes
     * a non-JPEG fixture, preserve it so the server can return its normal
     * validation error rather than changing the capture contract silently.
     */
    fun jpeg(bytes: ByteArray, kind: String): ByteArray {
        val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: return bytes
        return try {
            val output = ByteArrayOutputStream(bytes.size)
            val quality = if (kind == "selfie") SELFIE_QUALITY else DOCUMENT_QUALITY
            if (!bitmap.compress(Bitmap.CompressFormat.JPEG, quality, output)) return bytes
            output.toByteArray()
        } finally {
            bitmap.recycle()
        }
    }
}
