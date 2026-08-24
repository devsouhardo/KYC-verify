package com.veritas.sdk

import com.veritas.sdk.capture.QualityPolicy
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/**
 * The `/j/… ` surface, session-token authed — see sdks/README-contract.md. The
 * token is the only credential the client ever holds; no API key ever reaches
 * a device.
 *
 * ponytail: HttpURLConnection and org.json, both in the Android platform. An
 * HTTP client and a JSON mapper are two dependencies this SDK would ship into
 * every host app for six small calls with no streaming and no auth dance.
 */
class JourneyClient(baseUrl: String, val token: String) {
    private val base = URL(if (baseUrl.endsWith("/")) baseUrl else "$baseUrl/")
    val baseUrl: String get() = base.toExternalForm().removeSuffix("/")

    /** `GET /j/session`. Drives which native screens to show — and the capture gate. */
    fun bootstrap(): Bootstrap {
        val json = request("GET", url("j/session?token=${enc(token)}"), null)
        val quality = json.optJSONObject("quality")
        return Bootstrap(
            status = json.getString("status"),
            locale = json.optString("locale", "en"),
            documents = json.optJSONArray("documents").strings(),
            steps = json.optJSONArray("steps").strings(),
            redirectUrl = json.optString("redirect_url", "").ifEmpty { null },
            // Thresholds live in level config, never in this build. An older API
            // that does not send them yet leaves the gate off rather than
            // guessing a number the server does not agree with.
            quality = quality?.let { QualityPolicy(it.getDouble("blur_min"), it.getDouble("glare_max")) },
        )
    }

    fun consent(): String = request("POST", url("j/consent"), JSONObject().put("token", token)).getString("status")

    /** Fire from the capture screen so `/j/face` later hits a warm instance. */
    fun warmup() {
        runCatching { request("POST", url("j/warmup"), JSONObject().put("token", token)) }
    }

    /** `POST /j/upload-url`. `corners` is the detected document quad, if any. */
    fun uploadSlot(kind: String, frame: Int = 0, docType: String? = null, corners: List<Pair<Float, Float>>? = null): UploadSlot {
        val body = JSONObject().put("token", token).put("kind", kind).put("frame", frame)
        docType?.let { body.put("doc_type", it) }
        corners?.let { quad ->
            body.put("corners", org.json.JSONArray().apply {
                quad.forEach { put(org.json.JSONArray().put(it.first.toDouble()).put(it.second.toDouble())) }
            })
        }
        val json = request("POST", url("j/upload-url"), body)
        val headers = json.optJSONObject("headers")
        return UploadSlot(
            url = url(json.getString("url")),
            path = json.getString("path"),
            headers = headers?.keys()?.asSequence()?.associateWith { headers.getString(it) } ?: emptyMap(),
        )
    }

    /**
     * The G4 direct upload: a V4-signed PUT straight to GCS, bytes never
     * transit the API. The signed headers (`x-goog-content-length-range`) go up
     * verbatim — altering one invalidates the signature.
     */
    fun put(slot: UploadSlot, jpeg: ByteArray) {
        val conn = open(slot.url, "PUT")
        conn.setRequestProperty("Content-Type", "image/jpeg")
        conn.setFixedLengthStreamingMode(jpeg.size)
        slot.headers.forEach { (k, v) -> conn.setRequestProperty(k, v) }
        conn.doOutput = true
        conn.outputStream.use { it.write(jpeg) }
        conn.readOrThrow()
    }

    /**
     * Compress and deliver an upload now, or persist it for WorkManager when
     * the network is unavailable. A fresh signed slot is requested by the
     * worker on every retry, so signed URLs never have to survive a restart.
     */
    fun putOrQueue(
        context: android.content.Context,
        kind: String,
        jpeg: ByteArray,
        frame: Int = 0,
        docType: String? = null,
        corners: List<Pair<Float, Float>>? = null,
        stage: OfflineContinuationStage? = null,
        frameCount: Int? = null,
        queue: OfflineUploadQueue? = null,
    ): UploadDisposition {
        val compressed = com.veritas.sdk.capture.UploadCompression.jpeg(jpeg, kind)
        return try {
            put(uploadSlot(kind, frame, docType, corners), compressed)
            UploadDisposition.Uploaded
        } catch (error: JourneyException) {
            if (!error.isRetryable && !error.isExpired) throw error
            UploadDisposition.Queued(
                (queue ?: OfflineUploadQueue(context)).enqueue(
                    this, kind, jpeg, frame, docType, corners,
                    stage = stage ?: if (kind == "selfie") OfflineContinuationStage.FACE else OfflineContinuationStage.EXTRACT,
                    frameCount = frameCount,
                ),
            )
        } catch (error: IOException) {
            UploadDisposition.Queued(
                (queue ?: OfflineUploadQueue(context)).enqueue(
                    this, kind, jpeg, frame, docType, corners,
                    stage = stage ?: if (kind == "selfie") OfflineContinuationStage.FACE else OfflineContinuationStage.EXTRACT,
                    frameCount = frameCount,
                ),
            )
        } finally {
            compressed.fill(0)
        }
    }

    fun extract(): JSONObject = request("POST", url("j/extract"), JSONObject().put("token", token))

    /** `POST /j/confirm`. Edits are marked `edited`, never treated as OCR truth. */
    fun confirm(edits: Map<String, String> = emptyMap()): String {
        val json = JSONObject().also { e -> edits.forEach { (k, v) -> e.put(k, v) } }
        return request("POST", url("j/confirm"), JSONObject().put("token", token).put("edits", json)).getString("status")
    }

    /**
     * `POST /j/face`. Scores the selfie frames uploaded so far. The server may
     * answer with a turn prompt instead of a verdict — capture.LivenessCapture
     * owns that loop.
     */
    fun face(frameCount: Int): FaceResult {
        val json = request("POST", url("j/face"), JSONObject().put("token", token).put("frame_count", frameCount))
        if (json.getString("status") != "challenge") {
            return FaceResult.Done(json.getString("status"), json.optString("redirect_url", "").ifEmpty { null })
        }
        return FaceResult.Challenge(
            prompt = json.getString("prompt"),
            reason = json.optString("reason", "").ifEmpty { null },
            observed = json.optString("observed", "").ifEmpty { null },
            expected = json.optString("expected", "").ifEmpty { null },
        )
    }

    /** Poll the server-owned journey state after a queued upload is drained. */
    fun pollDecision(): DecisionPoll {
        val boot = bootstrap()
        return if (boot.status in TERMINAL_STATUSES) {
            DecisionPoll.Completed(boot.status, boot.redirectUrl)
        } else {
            DecisionPoll.Pending(boot.status)
        }
    }

    /**
     * Poll until a terminal decision is visible. This is intentionally a
     * bounded helper: the host can persist the token and call it again after a
     * process restart, while a push/webhook remains the backend authority.
     */
    fun awaitDecision(
        maxAttempts: Int = 30,
        intervalMillis: Long = 1_000L,
        onPending: (String) -> Unit = {},
    ): FaceResult.Done {
        repeat(maxAttempts) { attempt ->
            when (val result = pollDecision()) {
                is DecisionPoll.Completed -> return FaceResult.Done(result.status, result.redirectUrl)
                is DecisionPoll.Pending -> {
                    onPending(result.status)
                    if (attempt + 1 < maxAttempts) Thread.sleep(intervalMillis)
                }
            }
        }
        throw JourneyException("unavailable", "The verification decision is still pending.", 0)
    }

    fun abandon(): String = request("POST", url("j/abandon"), JSONObject().put("token", token)).getString("status")

    private fun url(path: String) = URL(base, path)

    private fun open(target: URL, method: String) = (target.openConnection() as HttpURLConnection).apply {
        requestMethod = method
        connectTimeout = 15_000
        readTimeout = 30_000
    }

    private fun request(method: String, target: URL, body: JSONObject?): JSONObject {
        val conn = open(target, method)
        if (body != null) {
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        val text = conn.readOrThrow()
        return if (text.isBlank()) JSONObject() else JSONObject(text)
    }

    /**
     * A 409 on any call means the session moved to a state the call no longer
     * applies to: the contract maps it to the `error` event with
     * `code: "bad_state"` and a re-bootstrap, so it stays distinguishable here.
     */
    private fun HttpURLConnection.readOrThrow(): String {
        val code = responseCode
        if (code in 200..299) return inputStream.use { it.readBytes().decodeToString() }
        val detail = errorStream?.use { it.readBytes().decodeToString() }.orEmpty()
        val parsed = runCatching { JSONObject(detail).getJSONObject("error") }.getOrNull()
        throw JourneyException(
            code = parsed?.optString("code").orEmpty().ifEmpty { if (code == 409) "bad_state" else "unavailable" },
            message = parsed?.optString("message").orEmpty().ifEmpty { "Request failed ($code)." },
            status = code,
        )
    }

    private fun enc(s: String) = java.net.URLEncoder.encode(s, "UTF-8")

    private fun org.json.JSONArray?.strings(): List<String> =
        if (this == null) emptyList() else (0 until length()).map { getString(it) }
}

data class Bootstrap(
    val status: String,
    val locale: String,
    val documents: List<String>,
    val steps: List<String>,
    val redirectUrl: String?,
    val quality: QualityPolicy?,
)

data class UploadSlot(val url: URL, val path: String, val headers: Map<String, String>)

/** What `POST /j/face` answers: a verdict, or one more turn to record. */
sealed class FaceResult {
    data class Done(val status: String, val redirectUrl: String?) : FaceResult()

    /**
     * `reason`/`observed`/`expected` are absent on the first prompt and present
     * on a re-issue — they say why the last burst didn't count, which is what
     * the corrective line shown to the applicant is built from.
     */
    data class Challenge(
        val prompt: String,
        val reason: String? = null,
        val observed: String? = null,
        val expected: String? = null,
    ) : FaceResult()
}

class JourneyException(val code: String, message: String, val status: Int) : IOException(message)

sealed class DecisionPoll {
    data class Pending(val status: String) : DecisionPoll()
    data class Completed(val status: String, val redirectUrl: String?) : DecisionPoll()
}

val JourneyException.isExpired: Boolean
    get() = status == 410 || code == "expired" || code == "session_expired"

val JourneyException.isRetryable: Boolean
    get() = status == 0 || status == 408 || status == 429 || status >= 500 || code == "unavailable"

internal val TERMINAL_STATUSES = setOf("approved", "review", "declined", "expired", "abandoned_consent", "canceled")
