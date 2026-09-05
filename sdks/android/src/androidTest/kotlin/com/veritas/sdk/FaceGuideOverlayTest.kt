package com.veritas.sdk

import android.graphics.Bitmap
import android.graphics.Canvas
import android.view.View
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.veritas.sdk.capture.FaceGuideOverlay
import com.veritas.sdk.capture.LivenessCapture
import java.io.File
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Renders the selfie guide in the states an applicant actually sees. The
 * assertions are the contract (the oval sits inside the view, and the turn cue
 * makes left, right and hold-still look different); the PNGs are the UI proof,
 * written to UTP's `additionalTestOutputDir` (see EdgeGuideOverlayTest for why
 * not app-private storage) — AGP copies it back to the host before the
 * post-run uninstall:
 * `sdks/android/build/outputs/androidTest-results/connected/debug/<device>/additional_test_output/`.
 */
@RunWith(AndroidJUnit4::class)
class FaceGuideOverlayTest {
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
    fun eachLivenessStateLooksDifferent() {
        val holding = render(LivenessCapture.Phase.HOLD_STILL, null, "selfie-hold-still.png")
        val left = render(LivenessCapture.Phase.TURN, FaceResult.Challenge("turn_left"), "selfie-turn-left.png")
        val right = render(LivenessCapture.Phase.TURN, FaceResult.Challenge("turn_right"), "selfie-turn-right.png")

        assertFalse("the turn cue must be visible", holding.contentEquals(left))
        assertFalse("the cue must be on the side being asked for", left.contentEquals(right))

        val overlay = overlay(LivenessCapture.Phase.HOLD_STILL, null)
        val guide = overlay.guide()
        assertTrue("the oval must sit inside the view", guide.left > 0 && guide.right < overlay.width)
        assertTrue("taller than wide, like a face", guide.height() > guide.width())
        // Applicants never see scores or system vocabulary, on screen or to a
        // screen reader — the prompt is an instruction.
        overlay.show(LivenessCapture.Phase.TURN, FaceResult.Challenge("turn_left"))
        assertTrue(overlay.contentDescription.toString().contains("LEFT"))
    }

    private fun overlay(phase: LivenessCapture.Phase, challenge: FaceResult.Challenge?) =
        FaceGuideOverlay(context).apply {
            show(phase, challenge)
            measure(
                View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(1920, View.MeasureSpec.EXACTLY),
            )
            layout(0, 0, 1080, 1920)
        }

    private fun render(phase: LivenessCapture.Phase, challenge: FaceResult.Challenge?, name: String): ByteArray {
        val view = overlay(phase, challenge)
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(android.graphics.Color.rgb(30, 30, 34))  // stand-in for the camera preview
        view.draw(Canvas(bitmap))
        val file = File(artifacts, name)
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return file.readBytes()
    }
}
