package com.veritas.sdk

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/**
 * The offline queue's persistence and retry arithmetic — the two things that
 * decide what a 2G applicant's upload does after the app is killed. Both were
 * reachable only from the instrumented suite, which runs on no automated gate
 * (no /dev/kvm on crabbox, Test Lab never invoked), so a drift here shipped
 * with `./gradlew build` green. No Context, no Robolectric.
 */
class OfflineQueueRecordTest {

    private fun payloadFile(): File {
        // QueueRecord.metadata walks two directories up from the payload, so a
        // record built on a one-deep path would NPE the moment it is touched.
        val root = File.createTempFile("veritas-queue", "").apply { delete(); mkdirs() }
        root.deleteOnExit()
        val payload = File(File(root, "payloads").apply { mkdirs() }, "q1.jpg")
        payload.writeBytes(byteArrayOf(1, 2, 3))
        return payload
    }

    private fun record(payload: File) = OfflineUploadQueue.QueueRecord(
        id = "q1",
        baseUrl = "https://api.example/j",
        token = "tok_test",
        kind = "doc-front",
        frame = 3,
        docType = "bd_nid_smart",
        corners = listOf(0.1f to 0.2f, 0.9f to 0.8f),
        stage = OfflineContinuationStage.CONFIRM,
        frameCount = 12,
        attempts = 2,
        nextAttemptAt = 1_700_000_000_000L,
        payload = payload,
    )

    @Test
    fun roundTripPreservesEveryFieldIncludingCorners() {
        val payload = payloadFile()
        val original = record(payload)
        val restored = OfflineUploadQueue.QueueRecord.from(
            org.json.JSONObject(original.json().toString()),
            payload,
        )
        assertEquals(original, restored)
        assertEquals(listOf(0.1f to 0.2f, 0.9f to 0.8f), restored.corners)
        assertEquals(File(payload.parentFile!!.parentFile!!, "q1.json"), restored.metadata)
    }

    @Test
    fun absentDocTypeAndFrameCountComeBackAsNullNotEmptyOrZero() {
        val payload = payloadFile()
        val restored = OfflineUploadQueue.QueueRecord.from(
            org.json.JSONObject(record(payload).copy(docType = null, frameCount = null).json().toString()),
            payload,
        )
        assertNull(restored.docType, "an absent doc_type must not become \"\"")
        assertNull(restored.frameCount, "an absent frame_count must not become 0 — 0 is a real frame index")
    }

    @Test
    fun aRecordWrittenBeforeStageExistedResumesAtDecision() {
        val payload = payloadFile()
        val legacy = record(payload).json().apply { remove("stage") }
        assertEquals(
            OfflineContinuationStage.DECISION,
            OfflineUploadQueue.QueueRecord.from(org.json.JSONObject(legacy.toString()), payload).stage,
        )
        assertEquals(OfflineContinuationStage.DECISION, OfflineContinuationStage.fromWire(null))
        assertEquals(OfflineContinuationStage.DECISION, OfflineContinuationStage.fromWire("not-a-stage"))
        assertEquals(OfflineContinuationStage.FACE, OfflineContinuationStage.fromWire("face"))
    }

    @Test
    fun backoffDoublesFromTenSecondsAndFlattensAtTheEighthShift() {
        assertEquals(10L, OfflineUploadQueue.backoffSeconds(1))
        assertEquals(20L, OfflineUploadQueue.backoffSeconds(2))
        assertEquals(1280L, OfflineUploadQueue.backoffSeconds(8))
        // 10 * 2^8 = 2560s (~43 min) is the real ceiling: the shift is capped at
        // 8, so the `min(60 * 60, …)` hour cap in defer() can never bind. Pinned
        // deliberately — raising the shift cap silently lengthens how long a
        // queued upload sits on a flaky link, and nothing else would notice.
        assertEquals(2560L, OfflineUploadQueue.backoffSeconds(9))
        assertEquals(2560L, OfflineUploadQueue.backoffSeconds(40))
    }
}
