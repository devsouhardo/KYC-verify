package com.veritas.sdk

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/** Device-runtime proof for durable metadata/payload storage and expiry UX. */
@RunWith(AndroidJUnit4::class)
class OfflineUploadQueueInstrumentedTest {
    private val context: Context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private lateinit var fake: FakeJourney

    @Before
    fun setUp() {
        fake = FakeJourney()
        clearQueue()
    }

    @After
    fun tearDown() {
        fake.close()
        clearQueue()
    }

    @Test
    fun queuedUploadSurvivesQueueRecreationAndDrainsAfterReconnect() {
        val client = JourneyClient(fake.baseUrl, "tok_test")
        fake.sessionStatuses.addAll(listOf("doc_captured", "doc_captured", "approved"))
        val first = OfflineUploadQueue(context, scheduleWork = false)
        first.enqueue(client, "doc-front", byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte(), 1, 2, 3))
        assertEquals(1, first.pendingCount())

        // New queue object models kill/relaunch. The record is app-private and
        // is not held in the original process's heap.
        val relaunched = OfflineUploadQueue(context, scheduleWork = false)
        assertEquals(1, relaunched.pendingCount())
        assertEquals(OfflineUploadQueue.ProcessResult.Success, relaunched.processPending())
        assertEquals(0, relaunched.pendingCount())
        assertEquals(1, fake.uploads.size)
        val continuation = relaunched.decisionContinuations().single()
        assertEquals(OfflineContinuationStage.EXTRACT, continuation.stage)
        assertEquals("doc-front", continuation.kind)

        // A second queue object models a killed/relaunched host. Its persisted
        // continuation drives pending -> terminal polling asynchronously.
        val resumed = OfflineUploadQueue(context, scheduleWork = false)
        val completion = AtomicReference<Result<FaceResult.Done>?>(null)
        val done = CountDownLatch(1)
        val pending = mutableListOf<String>()
        resumed.awaitDecision(continuation, maxAttempts = 3, intervalMillis = 1, onPending = { pending += it }) {
            completion.set(it)
            done.countDown()
        }
        assertTrue(done.await(5, TimeUnit.SECONDS))
        assertEquals(FaceResult.Done("approved", null), completion.get()!!.getOrThrow())
        assertEquals(listOf("doc_captured"), pending)
        assertTrue(resumed.decisionContinuations().isEmpty())
    }

    @Test
    fun drainedContinuationResumesDecisionAndPersistsTerminalEvent() {
        val client = JourneyClient(fake.baseUrl, "tok_resume")
        fake.sessionStatuses.addAll(listOf("doc_captured", "approved"))
        val root = OfflineUploadQueue(context, scheduleWork = false)
        root.enqueue(
            client,
            "doc-front",
            byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()),
            stage = OfflineContinuationStage.DECISION,
        )
        val relaunched = OfflineUploadQueue(context, scheduleWork = false)
        assertEquals(OfflineUploadQueue.ProcessResult.Success, relaunched.processPending())
        val continuation = relaunched.decisionContinuations().single()
        assertEquals(OfflineContinuationStage.DECISION, continuation.stage)

        val done = CountDownLatch(1)
        val result = AtomicReference<OfflineContinuationResult?>(null)
        relaunched.resume(continuation, maxAttempts = 1, intervalMillis = 1) {
            result.set(it)
            done.countDown()
        }
        assertTrue(done.await(5, TimeUnit.SECONDS))
        assertEquals(
            OfflineContinuationResult.Completed(FaceResult.Done("approved", null)),
            result.get(),
        )
        assertTrue(relaunched.consumeEvents().any { it is OfflineUploadEvent.TerminalDecision && it.status == "approved" })
    }

    @Test
    fun failedImmediateUploadReturnsQueuedWithFaceContinuation() {
        val queue = OfflineUploadQueue(context, scheduleWork = false)
        val client = JourneyClient("http://127.0.0.1:1", "tok_failed")
        val disposition = client.putOrQueue(
            context,
            "selfie",
            byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()),
            frame = 5,
            stage = OfflineContinuationStage.FACE,
            frameCount = 6,
            queue = queue,
        )
        assertTrue(disposition is UploadDisposition.Queued)
        val continuation = queue.decisionContinuations().single()
        assertEquals(OfflineContinuationStage.FACE, continuation.stage)
        assertEquals(5, continuation.frame)
        assertEquals(6, continuation.frameCount)
        assertEquals(1, queue.pendingCount())
    }

    @Test
    fun firstDocumentSideDrainRequiresHostReplayForTheRemainingSide() {
        val queue = OfflineUploadQueue(context, scheduleWork = false)
        queue.enqueue(
            JourneyClient(fake.baseUrl, "tok_document"),
            "doc-front",
            byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()),
            docType = "bd_nid_smart",
            stage = OfflineContinuationStage.DOCUMENT,
        )
        assertEquals(OfflineUploadQueue.ProcessResult.Success, queue.processPending())
        val continuation = queue.decisionContinuations().single()
        val done = CountDownLatch(1)
        val result = AtomicReference<OfflineContinuationResult?>(null)
        queue.resume(continuation) {
            result.set(it)
            done.countDown()
        }
        assertTrue(done.await(5, TimeUnit.SECONDS))
        assertEquals(
            OfflineContinuationResult.NeedsHostOperation(continuation),
            result.get(),
        )
        assertEquals("doc-front", continuation.kind)
        assertEquals("bd_nid_smart", continuation.docType)
        queue.advanceHostOperation(continuation, OfflineContinuationStage.EXTRACT, kind = "doc-back")
        val relaunched = OfflineUploadQueue(context, scheduleWork = false).decisionContinuations().single()
        assertEquals(OfflineContinuationStage.EXTRACT, relaunched.stage)
        assertEquals("doc-back", relaunched.kind)
    }

    @Test
    fun extractContinuationResumesFaceAndPersistsTerminalEvent() {
        val client = JourneyClient(fake.baseUrl, "tok_extract")
        fake.sessionStatuses.add("doc_captured")
        fake.extractStatus = "face_pending"
        val queue = OfflineUploadQueue(context, scheduleWork = false)
        queue.enqueue(
            client,
            "doc-front",
            byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()),
            stage = OfflineContinuationStage.EXTRACT,
        )
        assertEquals(OfflineUploadQueue.ProcessResult.Success, queue.processPending())
        val extract = queue.decisionContinuations().single()

        val firstDone = CountDownLatch(1)
        val first = AtomicReference<OfflineContinuationResult?>(null)
        queue.resume(extract) {
            first.set(it)
            firstDone.countDown()
        }
        assertTrue(firstDone.await(5, TimeUnit.SECONDS))
        val face = (first.get() as OfflineContinuationResult.NeedsHostOperation).continuation
        assertEquals(OfflineContinuationStage.FACE, face.stage)

        val terminalDone = CountDownLatch(1)
        val terminal = AtomicReference<OfflineContinuationResult?>(null)
        queue.resume(face) {
            terminal.set(it)
            terminalDone.countDown()
        }
        assertTrue(terminalDone.await(5, TimeUnit.SECONDS))
        assertEquals(OfflineContinuationResult.Completed(FaceResult.Done("approved", null)), terminal.get())
        assertTrue(queue.consumeEvents().any { it is OfflineUploadEvent.TerminalDecision && it.status == "approved" })
    }

    @Test
    fun expiredSessionPersistsCompletedExpiredAndReinviteEvent() {
        fake.sessionExpired = true
        val client = JourneyClient(fake.baseUrl, "tok_expired")
        OfflineUploadQueue(context, scheduleWork = false).enqueue(client, "doc-front", byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()))
        val queue = OfflineUploadQueue(context, scheduleWork = false)
        queue.processPending()
        val event = queue.consumeEvents().single() as OfflineUploadEvent.ExpiredSession
        assertEquals("tok_expired", event.token)
        assertEquals(VeritasEvent.Completed("expired"), event.completedEvent)
        assertTrue(event.requiresReinvite)
    }

    private fun clearQueue() {
        File(context.noBackupFilesDir, "veritas-upload-queue").deleteRecursively()
    }
}
