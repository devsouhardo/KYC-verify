package com.veritas.sdk

import android.graphics.Bitmap
import android.graphics.Canvas
import android.view.View
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.veritas.sdk.capture.EdgeGuideOverlay
import com.veritas.sdk.capture.Quality
import com.veritas.sdk.capture.QualityWarning
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Renders the edge guide in both states. The assertions are the contract (the
 * cutout is ID-1 shaped, the two states do not look the same); the PNGs it
 * leaves behind are the UI proof — they are written to UTP's
 * `additionalTestOutputDir`, never the host app's storage, so the purge
 * assertion stays honest. AGP 8.7 uninstalls the self-instrumenting test APK
 * immediately after the run (`uninstall_after_test: true`, not configurable
 * from here), which wipes app-private storage — cacheDir included — before a
 * script gets a chance to `adb pull` it. additionalTestOutputDir is the one
 * on-device path UTP copies back to the host itself, before that uninstall:
 * `sdks/android/build/outputs/androidTest-results/connected/debug/<device>/additional_test_output/`.
 */
@RunWith(AndroidJUnit4::class)
class EdgeGuideOverlayTest {
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val artifacts: File
        get() {
            val dir = InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")
            return if (dir != null) {
                File(dir).apply { mkdirs() }
            } else {
                InstrumentationRegistry.getInstrumentation().context.externalCacheDir
                    ?: InstrumentationRegistry.getInstrumentation().context.cacheDir
            }
        }

    @Test
    fun guideIsCardShapedAndSignalsReadiness() {
        val framing = render(Quality(40.0, 0.0, listOf(QualityWarning.BLUR)), "guide-framing.png")
        val ready = render(Quality(2600.0, 0.0, emptyList()), "guide-ready.png")

        val overlay = overlay(Quality(2600.0, 0.0, emptyList()))
        val guide = overlay.guide()
        assertEquals("cutout must be ID-1 shaped", 85.6f / 54f, guide.width() / guide.height(), 0.01f)
        assertTrue("guide must sit inside the view", guide.left > 0 && guide.right < overlay.width)
        assertFalse("the ready state must be visibly different", framing.contentEquals(ready))
    }

    private fun overlay(quality: Quality) = EdgeGuideOverlay(context).apply {
        this.quality = quality
        measure(
            View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY),
        )
        layout(0, 0, 1080, 1920)
    }

    private fun render(quality: Quality, name: String): ByteArray {
        val view = overlay(quality)
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(android.graphics.Color.rgb(30, 30, 34))  // stand-in for the camera preview
        view.draw(Canvas(bitmap))
        val file = File(artifacts, name)
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return file.readBytes()
    }
}
