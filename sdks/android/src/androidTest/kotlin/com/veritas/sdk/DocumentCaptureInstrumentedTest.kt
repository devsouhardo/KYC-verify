package com.veritas.sdk

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.veritas.sdk.capture.DocumentCapture
import com.veritas.sdk.capture.QualityWarning
import java.io.ByteArrayOutputStream
import java.io.File
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The capture gate on a real device runtime: real JPEG encoding, real
 * BitmapFactory decode, real upload.
 *
 * By default it runs against the in-process fake `/j/… `. Point it at a running
 * dev stack to prove the bytes land in the emulated GCS:
 *
 *   gradle connectedAndroidTest \
 *     -Pandroid.testInstrumentationRunnerArguments.apiUrl=http://10.0.2.2:8000 \
 *     -Pandroid.testInstrumentationRunnerArguments.apiKey=vk_test_localdevlocaldevlocal000 \
 *     -Pandroid.testInstrumentationRunnerArguments.gcsUrl=http://10.0.2.2:4588
 *
 * With `gcsUrl` (compose mode's emulated GCS) it also reads the uploaded object
 * back out of the bucket, so "the bytes landed" is asserted, not assumed.
 */
@RunWith(AndroidJUnit4::class)
class DocumentCaptureInstrumentedTest {
    private val context: Context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val args get() = InstrumentationRegistry.getArguments()

    private var fake: FakeJourney? = null
    private lateinit var client: JourneyClient
    private var live: LiveSession? = null

    @Before
    fun setUp() {
        val apiUrl = args.getString("apiUrl")
        if (apiUrl != null) {
            live = LiveSession.create(apiUrl, args.getString("apiKey")!!)
            client = JourneyClient(apiUrl, live!!.token)
            client.consent()
        } else {
            fake = FakeJourney()
            client = JourneyClient(fake!!.baseUrl, "tok_test")
        }
    }

    @After
    fun tearDown() {
        fake?.close()
    }

    @Test
    fun blurredRejectedSharpAcceptedAndUploaded() {
        val capture = DocumentCapture(client, client.bootstrap().quality)

        val blurred = jpeg(sharp = false)
        val rejected = capture.upload("doc-front", blurred, "bd_nid_smart", null)
        assertFalse("a blurred capture must not leave the device", rejected.ok)
        assertEquals(listOf(QualityWarning.BLUR), rejected.warnings)
        uploads()?.let { assertEquals("nothing may be PUT for a rejected frame", 0, it) }

        val sharp = jpeg(sharp = true)
        val accepted = capture.upload("doc-front", sharp, "bd_nid_smart", null)
        assertTrue("a sharp capture must pass, was $accepted", accepted.ok)
        uploads()?.let { assertEquals(1, it) }

        // Purged: the only copy of the image was this buffer, and the upload
        // confirm zeroed it. Nothing was ever written to disk (next test).
        assertTrue("still buffer must be zeroed after confirm", sharp.all { it == 0.toByte() })

        // Against a compose stack: the bytes really are in the bucket.
        val gcs = args.getString("gcsUrl")
        val session = live
        if (gcs != null && session != null) {
            val stored = fetch("$gcs/storage/v1/b/veritas-uploads/o/${session.id}%2Fdoc-front.jpg?alt=media")
            assertTrue("uploaded object must exist in the dev stack's GCS", stored.size > 1000)
            assertEquals(0xFF.toByte(), stored[0])
            assertEquals(0xD8.toByte(), stored[1])
        }
    }

    @Test
    fun captureLeavesNoImagesInAppStorage() {
        val capture = DocumentCapture(client, client.bootstrap().quality)
        capture.upload("doc-front", jpeg(sharp = true), "bd_nid_smart", null)

        val dirs = listOfNotNull(context.filesDir, context.cacheDir, context.noBackupFilesDir, context.externalCacheDir)
        val images = dirs.flatMap { it.walkTopDown().filter(File::isFile).toList() }
            // JPEG only: that is the only thing the capture path can produce, and
            // a library module's test app IS the target app — the guide-state
            // PNGs the overlay tests leave for `adb pull` live in these same
            // dirs and would otherwise fail this on every second run.
            .filter { it.length() > 0 && (it.extension.lowercase() in setOf("jpg", "jpeg") || it.readMagic()) }
        assertEquals("no captured image may survive on device: $images", emptyList<File>(), images)
    }

    /** PUTs the fake saw; null against a live stack, which counts nothing for us. */
    private fun uploads(): Int? = fake?.uploads?.size

    private fun fetch(url: String): ByteArray =
        (java.net.URL(url).openConnection() as java.net.HttpURLConnection).inputStream.use { it.readBytes() }

    private fun File.readMagic(): Boolean = inputStream().use { stream ->
        val head = ByteArray(3)
        stream.read(head) == 3 && head[0] == 0xFF.toByte() && head[1] == 0xD8.toByte() && head[2] == 0xFF.toByte()
    }

    /** A real JPEG: fine detail for the sharp case, a flat gradient for blur. */
    private fun jpeg(sharp: Boolean): ByteArray {
        val bitmap = Bitmap.createBitmap(1280, 800, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        // Card stock, not paper white: a real document's background sits below
        // the blown-out threshold, so it is detail that decides the verdict.
        canvas.drawColor(Color.rgb(225, 225, 225))
        val paint = Paint()
        if (sharp) {
            paint.color = Color.BLACK
            for (y in 0 until 800 step 8) canvas.drawRect(0f, y.toFloat(), 1280f, y + 4f, paint)
        } else {
            for (x in 0 until 1280) {
                paint.color = Color.rgb(60 + x * 100 / 1280, 60 + x * 100 / 1280, 60 + x * 100 / 1280)
                canvas.drawRect(x.toFloat(), 0f, x + 1f, 800f, paint)
            }
        }
        return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 82, it) }.toByteArray()
    }
}

/** Mints a real session against a running dev stack, the way a customer backend would. */
class LiveSession private constructor(val id: String, val token: String) {
    companion object {
        fun create(apiUrl: String, apiKey: String, reference: String = "android-e2e"): LiveSession {
            val conn = (java.net.URL("$apiUrl/v1/sessions").openConnection() as java.net.HttpURLConnection).apply {
                requestMethod = "POST"
                setRequestProperty("Authorization", "Bearer $apiKey")
                setRequestProperty("Content-Type", "application/json")
                doOutput = true
            }
            conn.outputStream.use { it.write("""{"level":"lv_local","reference":"$reference"}""".toByteArray()) }
            val body = conn.inputStream.use { it.readBytes().decodeToString() }
            val json = org.json.JSONObject(body)
            return LiveSession(json.getString("id"), json.getString("url").substringAfterLast("/s/"))
        }
    }
}
