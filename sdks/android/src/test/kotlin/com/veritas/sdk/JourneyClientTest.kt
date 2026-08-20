package com.veritas.sdk

import com.veritas.sdk.capture.CaptureQuality
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The `/j/… ` calls the capture module makes, against the fake surface. */
class JourneyClientTest {

    @Test
    fun bootstrapCarriesTheCapturePolicy() {
        FakeJourney(blurMin = 250.0, glareMax = 0.05).use { server ->
            val boot = JourneyClient(server.baseUrl, "tok_test").bootstrap()
            assertEquals("doc_captured", boot.status)
            assertEquals(listOf("bd_nid_smart"), boot.documents)
            assertEquals(250.0, boot.quality?.blurMin)
            assertEquals(0.05, boot.quality?.glareMax)
        }
    }

    /**
     * The gate is the server's, not the build's: the same frame passes or fails
     * purely on what the bootstrap said.
     */
    @Test
    fun movingTheServerThresholdMovesTheGate() {
        FakeJourney().use { server ->
            val client = JourneyClient(server.baseUrl, "tok_test")
            val frame = Frames.sharp()
            val loose = CaptureQuality.measureLuma(frame, Frames.W, Frames.H, Frames.W, client.bootstrap().quality!!)
            assertTrue(loose.ok)

            server.blurMin = loose.blurVariance * 2
            val strict = CaptureQuality.measureLuma(frame, Frames.W, Frames.H, Frames.W, client.bootstrap().quality!!)
            assertFalse(strict.ok, "same frame must fail once the level tightens")
        }
    }

    @Test
    fun signedHeadersGoUpVerbatim() {
        FakeJourney().use { server ->
            val client = JourneyClient(server.baseUrl, "tok_test")
            val slot = client.uploadSlot("doc-front", docType = "bd_nid_smart", corners = listOf(10f to 10f, 500f to 300f))
            assertEquals("doc-front.jpg", slot.path)
            client.put(slot, byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 1, 2, 3))

            val upload = server.uploads.single()
            assertEquals("/upload/doc-front", upload.path)
            assertEquals("0,8388608", upload.headers["x-goog-content-length-range"])
            assertEquals("image/jpeg", upload.headers["content-type"])
            assertEquals(6, upload.body.size)
        }
    }

    @Test
    fun outOfStateCallsSurfaceAsBadState() {
        FakeJourney().use { server ->
            val e = assertFailsWith<JourneyException> { JourneyClient(server.baseUrl, "tok_test").extract() }
            assertEquals("bad_state", e.code)
            assertEquals(409, e.status)
        }
    }
}
