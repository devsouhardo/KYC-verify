package com.veritas.reactnative

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.veritas.sdk.OfflineContinuationStage
import com.veritas.sdk.OfflineDecisionContinuation
import com.veritas.sdk.FaceResult
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CaptureReplayIntentTest {
    @Test
    fun firstDocumentSideReplayLaunchesTheRemainingSide() {
        val continuation = OfflineDecisionContinuation(
            baseUrl = "https://example.test",
            token = "tok_replay",
            stage = OfflineContinuationStage.DOCUMENT,
            kind = "doc-front",
            docType = "bd_nid_smart",
        )

        val intent = CaptureActivity.intent(
            InstrumentationRegistry.getInstrumentation().targetContext,
            continuation,
        )

        assertEquals("document", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_STAGE))
        assertEquals("doc-front", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_KIND))
        assertEquals("bd_nid_smart", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_DOC_TYPE))
        assertEquals(1, CaptureActivity.nextDocumentIndex("doc-front", listOf("doc-front", "doc-back")))
    }

    @Test
    fun faceReplayIntentCarriesThePersistedFrameCount() {
        val continuation = OfflineDecisionContinuation(
            baseUrl = "https://example.test",
            token = "tok_replay",
            stage = OfflineContinuationStage.FACE,
            kind = "selfie",
            frame = 15,
            frameCount = 16,
        )

        val challenge = FaceResult.Challenge(
            prompt = "turn_left",
            reason = "wrong_direction",
            observed = "right",
            expected = "left",
        )
        val intent = CaptureActivity.intent(
            InstrumentationRegistry.getInstrumentation().targetContext,
            continuation,
            challenge,
        )

        assertEquals("face", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_STAGE))
        assertEquals(15, intent.getIntExtra(CaptureActivity.EXTRA_REPLAY_FRAME, -1))
        assertEquals(16, intent.getIntExtra(CaptureActivity.EXTRA_REPLAY_FRAME_COUNT, -1))
        assertEquals("turn_left", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_CHALLENGE_PROMPT))
        assertEquals("wrong_direction", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_CHALLENGE_REASON))
        assertEquals("right", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_CHALLENGE_OBSERVED))
        assertEquals("left", intent.getStringExtra(CaptureActivity.EXTRA_REPLAY_CHALLENGE_EXPECTED))
    }
}
