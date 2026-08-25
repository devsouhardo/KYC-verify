package com.veritas.sdk

import com.veritas.sdk.capture.LivenessCapture
import java.io.OutputStreamWriter
import java.util.Base64
import java.net.HttpURLConnection
import java.net.URL
import kotlin.test.Test
import kotlin.test.assertTrue
import org.json.JSONObject

/**
 * The whole applicant journey against a REAL `/j`, not [FakeJourney].
 *
 * Every other test in this module is scored by a fake surface this repo wrote,
 * so a field or status rename in services/api breaks the SDK with all of them
 * green — the fake renames with the test, the deployed API does not. This is
 * the only Android test that would notice.
 *
 * Nothing here needs a device: `JourneyClient` is `java.net.URL` + `org.json`,
 * and [LivenessCapture.run] is the deliberately camera-free seam
 * `LivenessCaptureTest` already drives. That is what lets it run on crabbox,
 * where no AVD boots. Its iOS twin is
 * `testLivenessFlowAgainstDevLocalReachesDecision`.
 *
 * Opt in by env, so `./gradlew build` on a machine with no stack does not fail
 * for a reason unrelated to the diff. `cbx.sh android` sets it against compose,
 * which is what stops the skip from being permanent.
 */
class LiveJourneyTest {

    private val apiUrl: String? = System.getenv("VERITAS_ANDROID_API_URL")
    private val apiKey: String =
        System.getenv("VERITAS_ANDROID_API_KEY") ?: "vk_test_localdevlocaldevlocal000"

    @Test
    fun theLiveJourneyReachesADecision() {
        val api = apiUrl
        if (api.isNullOrBlank()) {
            println("SKIPPED LiveJourneyTest: set VERITAS_ANDROID_API_URL to run against a live stack")
            return
        }

        // "challenge" in the reference is load-bearing, not decoration: it is the
        // sandbox fixture selector (services/api/app/pipeline.py:547), and it is
        // what makes /j/face issue a turn prompt. Without it the loop returns on
        // its first call and the guided-burst half — the part FakeJourney cannot
        // vouch for — never runs. The iOS twin picks its reference the same way.
        val client = JourneyClient(api, mintToken(api, "android-live-challenge-${System.nanoTime()}"))
        client.consent()

        // A real, sharp JPEG — the same bytes the iOS twin sends. Content still
        // does not decide the verdict (a vk_test_ session answers from sandbox
        // templates), but it has to DECODE: with arbitrary bytes /j/extract left
        // the session at doc_captured and never reached the face step. Measured,
        // not assumed — that is what this assertion caught the first time it ran.
        val jpeg = Base64.getDecoder().decode(SHARP_JPEG_B64)
        for (kind in listOf("doc-front", "doc-back")) {
            client.put(client.uploadSlot(kind, docType = "bd_nid_smart"), jpeg)
        }

        val extracted = client.extract()
        assertTrue(
            extracted.getString("status") == "face_pending",
            "live /j/extract answered ${extracted.getString("status")}, not face_pending",
        )
        client.confirm()

        val prompts = mutableListOf<Any>()
        val capture = LivenessCapture(client)
        val done = try {
            capture.run(
                onPhase = { _, challenge -> challenge?.let { prompts += it } },
                burst = { count, base, _ ->
                    repeat(count) { i ->
                        client.put(client.uploadSlot("selfie", frame = base + i), jpeg)
                    }
                },
            )
        } finally {
            capture.release()
        }

        assertTrue(
            done.status in setOf("approved", "review", "declined"),
            "live journey ended at ${done.status}, which is not a decision",
        )
        // The sandbox challenge fixture must still issue a prompt: without one
        // the loop returns on its first /j/face and the turn path — the half a
        // fake cannot vouch for — never ran.
        assertTrue(prompts.isNotEmpty(), "the live /j/face issued no challenge prompt")
    }

    /** `POST /v1/sessions` with the seeded test key, the way an integrator does. */
    private fun mintToken(api: String, reference: String): String {
        val conn = URL("${api.removeSuffix("/")}/v1/sessions").openConnection() as HttpURLConnection
        conn.requestMethod = "POST"
        conn.setRequestProperty("Authorization", "Bearer $apiKey")
        conn.setRequestProperty("Content-Type", "application/json")
        conn.doOutput = true
        OutputStreamWriter(conn.outputStream).use {
            it.write(JSONObject().put("level", "lv_local").put("reference", reference).toString())
        }
        check(conn.responseCode in 200..299) {
            "POST /v1/sessions -> ${conn.responseCode}: ${conn.errorStream?.readBytes()?.decodeToString()}"
        }
        // The token is the tail of the applicant `url`, not a field of its own —
        // same shape the iOS twin reads, and the same one an integrator emails.
        val url = JSONObject(conn.inputStream.readBytes().decodeToString()).getString("url")
        return url.substringAfterLast("/s/").also {
            check(it.isNotBlank() && it != url) { "no /s/<token> in session url: $url" }
        }
    }
}

/** 64x48 grey-ramp JPEG, shared verbatim with the iOS suite's `makeJPEG(sharp:)`
    Linux fallback so both SDKs' live journeys upload identical bytes. */
private val SHARP_JPEG_B64 =
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIj" +
        "JSUlFhwpLCgkKyEkJST/wAALCAAwAEABAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUF" +
        "BAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVW" +
        "V1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi" +
        "4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/AMr/AIVX/wBW6/8Al5//AGdH/Cq/+rdf/Lz/APs6P+FV/wDVuv8A5ef/ANnR/wAK" +
        "r/6t1/8ALz/+zo/4VX/1br/5ef8A9nR/wqv/AKt1/wDLz/8As6P+FV/9W6/+Xn/9nR/wqv8A6t1/8vP/AOzo/wCFV/8AVuv/AJef" +
        "/wBnR/wqv/q3X/y8/wD7Oj/hVf8A1br/AOXn/wDZ0f8ACq/+rdf/AC8//s6P+FV/9W6/+Xn/APZ0f8Kr/wCrdf8Ay8//ALOj/hVf" +
        "/Vuv/l5//Z0f8Kr/AOrdf/Lz/wDs6P8AhVf/AFbr/wCXn/8AZ0f8Kr/6t1/8vP8A+zo/4VX/ANW6/wDl5/8A2dH/AAqv/q3X/wAv" +
        "P/7Oj/hVf/Vuv/l5/wD2dH/Cq/8Aq3X/AMvP/wCzo/4VX/1br/5ef/2dH/Cq/wDq3X/y8/8A7Oj/AIVX/wBW6/8Al5//AGdH/Cq/" +
        "+rdf/Lz/APs6P+FV/wDVuv8A5ef/ANnR/wAKr/6t1/8ALz/+zo/4VX/1br/5ef8A9nR/wqv/AKt1/wDLz/8As6P+FV/9W6/+Xn/9" +
        "nR/wqv8A6t1/8vP/AOzo/wCFV/8AVuv/AJef/wBnR/wqv/q3X/y8/wD7Oj/hVf8A1br/AOXn/wDZ0f8ACq/+rdf/AC8//s6P+FV/" +
        "9W6/+Xn/APZ0f8Kr/wCrdf8Ay8//ALOj/hVf/Vuv/l5//Z0f8Kr/AOrdf/Lz/wDs6P8AhVf/AFbr/wCXn/8AZ0f8Kr/6t1/8vP8A" +
        "+zo/4VX/ANW6/wDl5/8A2dH/AAqv/q3X/wAvP/7Oj/hVf/Vuv/l5/wD2dH/Cq/8Aq3X/AMvP/wCzo/4VX/1br/5ef/2dH/Cq/wDq" +
        "3X/y8/8A7Ov/2Q=="
