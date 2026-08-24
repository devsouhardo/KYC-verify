package com.veritas.sdk

import com.veritas.sdk.capture.LivenessCapture
import com.veritas.sdk.capture.challengeGuidance
import com.veritas.sdk.capture.promptMessage
import java.util.concurrent.atomic.AtomicInteger
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The challenge loop, camera out of the way: a scripted `/j/face` drives the
 * same code the capture screen runs, so the burst sizes, frame indices and
 * re-issue behavior are asserted without a device.
 */
class LivenessCaptureTest {

    /** Runs the loop, uploading each burst frame the way the camera path does. */
    private fun drive(server: FakeJourney): Run {
        val client = JourneyClient(server.baseUrl, "tok_test")
        val capture = LivenessCapture(client)
        val run = Run()
        try {
            run.done = capture.run(
                onPhase = { phase, challenge -> run.phases += phase to challenge },
                burst = { count, base, _ ->
                    repeat(count) { i ->
                        run.frames += base + i
                        client.put(client.uploadSlot("selfie", frame = base + i), byteArrayOf(1, 2, 3))
                    }
                },
            )
        } finally {
            capture.release()
        }
        return run
    }

    class Run {
        val phases = mutableListOf<Pair<LivenessCapture.Phase, FaceResult.Challenge?>>()
        val frames = mutableListOf<Int>()
        var done: FaceResult.Done? = null
    }

    @Test
    fun oneHoldStillBurstIsScoredWhenNoChallengeComesBack() {
        FakeJourney().use { server ->
            val run = drive(server)

            assertEquals("approved", run.done?.status)
            assertEquals((0 until LivenessCapture.HOLD_FRAMES).toList(), run.frames)
            assertEquals(listOf(LivenessCapture.HOLD_FRAMES), server.faceCalls)
            assertEquals(LivenessCapture.HOLD_FRAMES, server.uploads.size)
        }
    }

    /**
     * The Verify case: a failed challenge comes back as a *new* prompt with the
     * reason attached, the applicant records another burst under it, and the
     * session only resolves once the server stops re-issuing.
     */
    @Test
    fun aFailedChallengeReIssuesAFreshPromptUntilItPasses() {
        FakeJourney().use { server ->
            val call = AtomicInteger()
            server.face = {
                when (call.getAndIncrement()) {
                    0 -> FakeJourney.challenge("turn_left")
                    1 -> FakeJourney.challenge("turn_right", reason = "wrong_direction", observed = "left", expected = "left")
                    else -> FakeJourney.approved("review")
                }
            }

            val run = drive(server)

            assertEquals("review", run.done?.status)
            // Straight burst, then two guided ones — one ordered frame sequence.
            val expected = LivenessCapture.HOLD_FRAMES + 2 * LivenessCapture.CHALLENGE_FRAMES
            assertEquals((0 until expected).toList(), run.frames)
            // Each score counts every frame uploaded so far, never just the burst.
            assertEquals(listOf(6, 16, 26), server.faceCalls)

            val prompts = run.phases.filter { it.first == LivenessCapture.Phase.TURN }
            assertEquals(listOf("turn_left", "turn_right"), prompts.map { it.second?.prompt })
            assertNull(prompts[0].second?.reason, "a first prompt has nothing to correct")
            assertEquals("wrong_direction", prompts[1].second?.reason)
            assertEquals(
                listOf(
                    LivenessCapture.Phase.HOLD_STILL,
                    LivenessCapture.Phase.CHECKING,
                    LivenessCapture.Phase.TURN,
                    LivenessCapture.Phase.CHECKING,
                    LivenessCapture.Phase.TURN,
                    LivenessCapture.Phase.CHECKING,
                ),
                run.phases.map { it.first },
            )
        }
    }

    @Test
    fun persistedChallengeContinuesAtTheNextFrameWithoutRepeatingHoldStill() {
        FakeJourney().use { server ->
            server.face = { FakeJourney.approved("review") }
            val capture = LivenessCapture(JourneyClient(server.baseUrl, "tok_test"))
            val frames = mutableListOf<Int>()
            val phases = mutableListOf<Pair<LivenessCapture.Phase, FaceResult.Challenge?>>()
            try {
                val done = capture.run(
                    initialFrameCount = 6,
                    initialChallenge = FaceResult.Challenge("turn_left"),
                    onPhase = { phase, challenge -> phases += phase to challenge },
                    burst = { count, base, _ -> repeat(count) { frames += base + it } },
                )
                assertEquals("review", done.status)
            } finally {
                capture.release()
            }
            assertEquals((6 until 16).toList(), frames)
            assertEquals(listOf(16), server.faceCalls)
            assertEquals(listOf(LivenessCapture.Phase.TURN, LivenessCapture.Phase.CHECKING), phases.map { it.first })
            assertEquals("turn_left", phases.first().second?.prompt)
        }
    }

    /** A server that never stops prompting must not run the frame index past
        what `/j/upload-url` accepts. */
    @Test
    fun theLoopStopsBeforeTheFrameCeiling() {
        FakeJourney().use { server ->
            server.face = { FakeJourney.challenge("turn_left") }
            val e = assertFailsWith<JourneyException> { drive(server) }
            assertEquals("unavailable", e.code)
            assertTrue(server.uploads.size <= LivenessCapture.MAX_SELFIE_FRAMES)
        }
    }

    /** Applicant-facing copy: instructions, never scores or server vocabulary. */
    @Test
    fun guidanceNamesTheDirectionAndNeverAScore() {
        assertEquals("Turn your head to the LEFT", promptMessage("turn_left"))
        val wrong = FaceResult.Challenge("turn_right", reason = "wrong_direction", observed = "right", expected = "left")
        assertEquals("You turned right but we asked for left. This time turn right.", challengeGuidance(wrong))
        assertTrue(challengeGuidance(FaceResult.Challenge("turn_left", reason = "no_turn"))!!.contains("left"))
        assertNull(challengeGuidance(FaceResult.Challenge("turn_left")), "a first prompt carries no correction")
        assertNull(challengeGuidance(FaceResult.Challenge("turn_left", reason = "expired")))
    }
}
