package com.veritas.sdk

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.veritas.sdk.capture.CaptureQuality
import com.veritas.sdk.capture.DocumentCapture
import com.veritas.sdk.capture.LivenessCapture
import com.veritas.sdk.capture.challengeGuidance
import java.io.ByteArrayOutputStream
import java.util.concurrent.atomic.AtomicInteger
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Liveness on a real device runtime: real JPEG decode for frame selection, and
 * — pointed at a stack — a whole document + liveness run that ends in a
 * decision, challenge loop included.
 *
 *   scripts/dev-local.sh up
 *   gradle connectedDebugAndroidTest \
 *     -Pandroid.testInstrumentationRunnerArguments.apiUrl=http://10.0.2.2:8000 \
 *     -Pandroid.testInstrumentationRunnerArguments.apiKey=vk_test_localdevlocaldevlocal000
 *
 * Without `apiUrl` it runs against the in-process fake `/j/… `, which scripts
 * the same re-issue loop.
 */
@RunWith(AndroidJUnit4::class)
class LivenessCaptureInstrumentedTest {
    private val context: Context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val args get() = InstrumentationRegistry.getArguments()

    private var fake: FakeJourney? = null
    private lateinit var client: JourneyClient
    private var live: LiveSession? = null

    @Before
    fun setUp() {
        val apiUrl = args.getString("apiUrl")
        if (apiUrl != null) {
            // "challenge" in the reference is the sandbox fixture that makes the
            // server demand a turn (app/pipeline.py), so the loop is exercised.
            live = LiveSession.create(apiUrl, args.getString("apiKey")!!, "android-e2e-challenge")
            client = JourneyClient(apiUrl, live!!.token)
            client.consent()
        } else {
            val server = FakeJourney().also { fake = it }
            val call = AtomicInteger()
            server.face = {
                when (call.getAndIncrement()) {
                    0 -> FakeJourney.challenge("turn_left")
                    1 -> FakeJourney.challenge("turn_right", reason = "no_turn", observed = "none", expected = "left")
                    else -> FakeJourney.approved()
                }
            }
            client = JourneyClient(server.baseUrl, "tok_test")
        }
    }

    @After
    fun tearDown() {
        fake?.close()
    }

    /** A camera that has not woken up yet hands back black frames; they must be
        re-grabbed, not uploaded — the real decode path decides that. */
    @Test
    fun blackFramesAreRecognisedOnDevice() {
        assertTrue(CaptureQuality.isBlack(selfieJpeg(black = true)))
        assertFalse(CaptureQuality.isBlack(selfieJpeg(black = false)))
    }

    @Test
    fun documentAndLivenessReachADecision() {
        val session = live
        if (session != null) {
            val capture = DocumentCapture(client, client.bootstrap().quality)
            assertTrue(capture.upload("doc-front", docJpeg(), "bd_nid_smart", null).ok)
            assertTrue(capture.upload("doc-back", docJpeg(), "bd_nid_smart", null).ok)
            client.extract()
            client.confirm()
            assertEquals("face_pending", client.bootstrap().status)
        }

        val prompts = mutableListOf<FaceResult.Challenge>()
        val liveness = LivenessCapture(client)
        val done = try {
            liveness.run(
                onPhase = { _, challenge -> challenge?.let { prompts += it } },
                burst = { count, base, _ ->
                    repeat(count) { i -> client.put(client.uploadSlot("selfie", frame = base + i), selfieJpeg(black = false)) }
                },
            )
        } finally {
            liveness.release()
        }

        assertTrue("a decision must come out of the loop, got $done", done.status in setOf("approved", "review", "declined"))
        assertTrue("the turn challenge must have been issued", prompts.isNotEmpty())
        // A re-issue carries a reason, and the reason turns into an instruction.
        prompts.filter { it.reason != null }.forEach {
            assertTrue("guidance for ${it.reason}", challengeGuidance(it)!!.isNotEmpty())
        }
    }

    /** A face-ish frame: something with detail, and a black one for the gate. */
    private fun selfieJpeg(black: Boolean): ByteArray {
        val bitmap = Bitmap.createBitmap(640, 480, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(if (black) Color.BLACK else Color.rgb(180, 160, 150))
        if (!black) {
            val paint = Paint().apply { color = Color.rgb(40, 30, 30) }
            canvas.drawOval(200f, 120f, 440f, 400f, paint)
        }
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 82, it) }.toByteArray()
    }

    /** Fine detail, so the capture gate passes it. */
    private fun docJpeg(): ByteArray {
        val bitmap = Bitmap.createBitmap(1280, 800, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(Color.rgb(225, 225, 225))
        val paint = Paint().apply { color = Color.BLACK }
        for (y in 0 until 800 step 8) canvas.drawRect(0f, y.toFloat(), 1280f, y + 4f, paint)
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 82, it) }.toByteArray()
    }
}
