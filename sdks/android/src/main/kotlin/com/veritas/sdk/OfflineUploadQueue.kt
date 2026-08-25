package com.veritas.sdk

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.veritas.sdk.capture.UploadCompression
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.math.min
import org.json.JSONArray
import org.json.JSONObject

/** The result a host receives when an upload was accepted for later delivery. */
sealed class UploadDisposition {
    data object Uploaded : UploadDisposition()
    data class Queued(val id: String) : UploadDisposition()
}

/**
 * Events persisted by the worker so a process restart cannot lose a terminal
 * session outcome. The host should emit [completedEvent] and ask its backend
 * for a fresh invite when [requiresReinvite] is true.
 */
sealed class OfflineUploadEvent {
    data class ExpiredSession(val token: String) : OfflineUploadEvent() {
        val completedEvent: VeritasEvent = VeritasEvent.Completed("expired")
        val requiresReinvite: Boolean = true
    }

    data class TerminalDecision(val token: String, val status: String) : OfflineUploadEvent() {
        val completedEvent: VeritasEvent = VeritasEvent.Completed(status)
    }
}

/** The operation a relaunched native coordinator must perform next. */
enum class OfflineContinuationStage(val wireValue: String) {
    DOCUMENT("document"),
    EXTRACT("extract"),
    CONFIRM("confirm"),
    FACE("face"),
    DECISION("decision");

    companion object {
        fun fromWire(value: String?): OfflineContinuationStage = values().firstOrNull { it.wireValue == value } ?: DECISION
    }
}

/** Session credentials and the next operation retained until completion. */
data class OfflineDecisionContinuation(
    val baseUrl: String,
    val token: String,
    val stage: OfflineContinuationStage = OfflineContinuationStage.DECISION,
    val kind: String? = null,
    val frame: Int = 0,
    val frameCount: Int? = null,
    val docType: String? = null,
)

/**
 * A restart-safe upload queue. Image bytes live in app-private files and the
 * small JSON record carries enough information to request a fresh signed slot
 * after the old one expires. WorkManager owns retries and network gating.
 */
class OfflineUploadQueue(
    context: Context,
    private val scheduleWork: Boolean = true,
) {
    private val appContext = context.applicationContext
    // noBackupFilesDir is still durable across process death/relaunch, but
    // prevents a session token and evidence bytes entering Android backup.
    private val root = File(appContext.noBackupFilesDir, "veritas-upload-queue")
    private val payloads = File(root, "payloads")
    private val events = File(root, "events")
    private val continuations = File(root, "continuations")

    init {
        root.mkdirs()
        payloads.mkdirs()
        events.mkdirs()
        continuations.mkdirs()
    }

    /** Persist the compressed JPEG before scheduling background delivery. */
    fun enqueue(
        client: JourneyClient,
        kind: String,
        jpeg: ByteArray,
        frame: Int = 0,
        docType: String? = null,
        corners: List<Pair<Float, Float>>? = null,
        stage: OfflineContinuationStage = defaultStage(kind),
        frameCount: Int? = null,
    ): String {
        val id = UUID.randomUUID().toString()
        val payload = File(payloads, "$id.jpg")
        val metadata = File(root, "$id.json")
        val compressed = UploadCompression.jpeg(jpeg, kind)
        try {
            atomicWrite(payload) { it.write(compressed) }
            atomicWrite(metadata) {
                it.write(
                    QueueRecord(
                        id = id,
                        baseUrl = client.baseUrl,
                        token = client.token,
                        kind = kind,
                        frame = frame,
                        docType = docType,
                        corners = corners,
                        stage = stage,
                        frameCount = frameCount,
                        attempts = 0,
                        nextAttemptAt = 0L,
                        payload = payload,
                    ).json().toString().toByteArray(),
                )
            }
            atomicWrite(File(continuations, "$id.json")) {
                it.write(
                    JSONObject()
                        .put("base_url", client.baseUrl)
                        .put("token", client.token)
                        .put("stage", stage.wireValue)
                        .put("kind", kind)
                        .put("frame", frame)
                        .put("frame_count", frameCount)
                        .put("doc_type", docType)
                        .toString()
                        .toByteArray(),
                )
            }
        } catch (error: Throwable) {
            payload.delete()
            metadata.delete()
            File(continuations, "$id.json").delete()
            throw error
        } finally {
            compressed.fill(0)
        }
        if (scheduleWork) schedule()
        return id
    }

    /** Current pending count, useful for showing a low-bandwidth indicator. */
    fun pendingCount(): Int = records().size

    /** Whether this persisted session still has bytes that must precede replay. */
    fun hasPendingUploads(continuation: OfflineDecisionContinuation): Boolean = records().any {
        it.baseUrl.trimEnd('/') == continuation.baseUrl.trimEnd('/') && it.token == continuation.token
    }

    /** Drain due uploads while the host is active; WorkManager remains the OS retry path. */
    fun drain(completion: (Boolean) -> Unit) {
        Thread {
            completion(processPending() == ProcessResult.Success)
        }.start()
    }

    /** Events are one-shot: reading them acknowledges delivery to the host UI. */
    fun consumeEvents(): List<OfflineUploadEvent> {
        return events.listFiles()?.sortedBy { it.name }?.mapNotNull { file ->
            val event = runCatching { JSONObject(file.readText()) }.getOrNull()
            file.delete()
            when (event?.optString("type")) {
                "expired" -> OfflineUploadEvent.ExpiredSession(event.optString("token"))
                "completed" -> OfflineUploadEvent.TerminalDecision(event.optString("token"), event.optString("status"))
                else -> null
            }
        }.orEmpty()
    }

    /** Continuations survive queue drain and process death until completion. */
    fun decisionContinuations(): List<OfflineDecisionContinuation> = continuations.listFiles()
        ?.sortedBy { it.name }
        ?.mapNotNull { file ->
            runCatching {
                val json = JSONObject(file.readText())
                OfflineDecisionContinuation(
                    baseUrl = json.getString("base_url"),
                    token = json.getString("token"),
                    stage = OfflineContinuationStage.fromWire(if (json.has("stage")) json.optString("stage") else null),
                    kind = json.optString("kind", "").ifEmpty { null },
                    frame = json.optInt("frame", 0),
                    frameCount = if (json.has("frame_count") && !json.isNull("frame_count")) json.optInt("frame_count") else null,
                    docType = json.optString("doc_type", "").ifEmpty { null },
                )
            }.getOrNull()
        }
        ?.distinctBy { listOf(it.baseUrl, it.token, it.stage, it.kind, it.frame, it.frameCount, it.docType) }
        .orEmpty()

    /** Run the durable next operation after uploads have drained. */
    fun resume(
        continuation: OfflineDecisionContinuation,
        maxAttempts: Int = 30,
        intervalMillis: Long = 1_000L,
        onPending: (OfflineDecisionContinuation, String) -> Unit = { _, _ -> },
        completion: (OfflineContinuationResult) -> Unit,
    ) {
        Thread {
            val client = JourneyClient(continuation.baseUrl, continuation.token)
            val result = runCatching {
                when (continuation.stage) {
                    OfflineContinuationStage.DOCUMENT,
                    OfflineContinuationStage.CONFIRM -> OfflineContinuationResult.NeedsHostOperation(continuation)
                    OfflineContinuationStage.EXTRACT -> {
                        val extracted = client.extract()
                        when (extracted.optString("status")) {
                            "face_pending" -> {
                                client.confirm()
                                val next = continuation.copy(stage = OfflineContinuationStage.FACE)
                                transition(continuation, next)
                                OfflineContinuationResult.NeedsHostOperation(next)
                            }
                            in TERMINAL_STATUSES -> finishContinuation(continuation, extracted.optString("status"), null)
                            else -> OfflineContinuationResult.Pending(continuation, extracted.optString("status"))
                        }
                    }
                    OfflineContinuationStage.FACE -> when (val face = client.face(continuation.frameCount ?: continuation.frame)) {
                        is FaceResult.Done -> finishContinuation(continuation, face.status, face.redirectUrl)
                        is FaceResult.Challenge -> OfflineContinuationResult.NeedsHostOperation(continuation, face)
                    }
                    OfflineContinuationStage.DECISION -> {
                        val done = client.awaitDecision(
                            maxAttempts = maxAttempts,
                            intervalMillis = intervalMillis,
                            onPending = { onPending(continuation, it) },
                        )
                        finishContinuation(continuation, done.status, done.redirectUrl)
                    }
                }
            }.getOrElse { OfflineContinuationResult.Failed(continuation, it) }
            completion(result)
        }.start()
    }

    /** Advance a foreground-owned operation without dropping restart state. */
    fun advanceHostOperation(
        continuation: OfflineDecisionContinuation,
        stage: OfflineContinuationStage,
        kind: String? = continuation.kind,
        frame: Int = continuation.frame,
        frameCount: Int? = continuation.frameCount,
    ): OfflineDecisionContinuation = continuation.copy(
        stage = stage,
        kind = kind,
        frame = frame,
        frameCount = frameCount,
    ).also { transition(continuation, it) }

    /** Persist and clear the terminal result produced by foreground host UI. */
    fun finishHostOperation(
        continuation: OfflineDecisionContinuation,
        status: String,
        redirectUrl: String? = null,
    ): OfflineContinuationResult = finishContinuation(continuation, status, redirectUrl)

    /**
     * Resume a persisted session's decision poll from a worker/background
     * thread. The continuation is removed only after a server terminal status
     * is observed, so a killed host can construct a new queue and try again.
     */
    fun awaitDecision(
        continuation: OfflineDecisionContinuation,
        maxAttempts: Int = 30,
        intervalMillis: Long = 1_000L,
        onPending: (String) -> Unit = {},
        completion: (Result<FaceResult.Done>) -> Unit,
    ) {
        Thread {
            val result = runCatching {
                JourneyClient(continuation.baseUrl, continuation.token).awaitDecision(
                    maxAttempts = maxAttempts,
                    intervalMillis = intervalMillis,
                    onPending = onPending,
                )
            }
            if (result.isSuccess) clearContinuation(continuation)
            completion(result)
        }.start()
    }

    internal fun processPending(): ProcessResult {
        var madeProgress = false
        for (record in records().sortedBy { it.nextAttemptAt }) {
            if (record.nextAttemptAt > System.currentTimeMillis()) continue
            try {
                val client = JourneyClient(record.baseUrl, record.token)
                // The bootstrap is deliberately repeated: a signed URL from a
                // previous process may be stale, and this is where expiry is
                // surfaced as the contract's completed:expired event.
                if (client.bootstrap().status == "expired") {
                    expire(record)
                    madeProgress = true
                    continue
                }
                val bytes = record.payload.readBytes()
                try {
                    client.put(
                        client.uploadSlot(
                            kind = record.kind,
                            frame = record.frame,
                            docType = record.docType,
                            corners = record.corners,
                        ),
                        bytes,
                    )
                } finally {
                    bytes.fill(0)
                }
                remove(record)
                madeProgress = true
            } catch (error: JourneyException) {
                if (error.isExpired) {
                    expire(record)
                    madeProgress = true
                    continue
                }
                if (error.isRetryable) {
                    defer(record)
                    return ProcessResult.Retry
                }
                return ProcessResult.Failure
            } catch (_: IOException) {
                defer(record)
                return ProcessResult.Retry
            }
        }
        if (records().isNotEmpty()) schedule()
        return if (madeProgress || records().isEmpty()) ProcessResult.Success else ProcessResult.Retry
    }

    internal fun schedule() {
        val nextAttempt = records().minOfOrNull { it.nextAttemptAt } ?: 0L
        val delay = (nextAttempt - System.currentTimeMillis()).coerceAtLeast(0L)
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val request = OneTimeWorkRequest.Builder(OfflineUploadWorker::class.java)
            .setConstraints(constraints)
            .setInitialDelay(delay, TimeUnit.MILLISECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 10, TimeUnit.SECONDS)
            .build()
        runCatching {
            WorkManager.getInstance(appContext).enqueueUniqueWork(
                WORK_NAME,
                ExistingWorkPolicy.KEEP,
                request,
            )
        }
    }

    private fun records(): List<QueueRecord> = root.listFiles { file -> file.extension == "json" }
        ?.mapNotNull { file ->
            runCatching {
                val payload = File(payloads, "${file.nameWithoutExtension}.jpg")
                val record = QueueRecord.from(JSONObject(file.readText()), payload)
                if (payload.isFile) record else {
                    file.delete()
                    clearContinuation(OfflineDecisionContinuation(record.baseUrl, record.token))
                    null
                }
            }.getOrNull()
        }
        .orEmpty()

    private fun defer(record: QueueRecord) {
        val attempts = record.attempts + 1
        val seconds = backoffSeconds(attempts)
        val updated = record.copy(attempts = attempts, nextAttemptAt = System.currentTimeMillis() + seconds * 1000)
        atomicWrite(record.metadata) { it.write(updated.json().toString().toByteArray()) }
        schedule()
    }

    private fun expire(record: QueueRecord) {
        remove(record)
        clearContinuation(OfflineDecisionContinuation(record.baseUrl, record.token))
        val event = File(events, "${record.id}.json")
        atomicWrite(event) {
            it.write(JSONObject().put("type", "expired").put("token", record.token).toString().toByteArray())
        }
    }

    private fun finishContinuation(
        continuation: OfflineDecisionContinuation,
        status: String,
        redirectUrl: String?,
    ): OfflineContinuationResult {
        clearContinuation(continuation)
        val event = File(events, "completed-${UUID.randomUUID()}.json")
        atomicWrite(event) {
            it.write(
                JSONObject()
                    .put("type", "completed")
                    .put("token", continuation.token)
                    .put("status", status)
                    .put("redirect_url", redirectUrl)
                    .toString().toByteArray(),
            )
        }
        return OfflineContinuationResult.Completed(FaceResult.Done(status, redirectUrl))
    }

    private fun remove(record: QueueRecord) {
        record.metadata.delete()
        record.payload.delete()
    }

    private fun clearContinuation(continuation: OfflineDecisionContinuation) {
        continuations.listFiles()?.forEach { file ->
            val matches = runCatching {
                val json = JSONObject(file.readText())
                json.optString("base_url") == continuation.baseUrl &&
                    json.optString("token") == continuation.token
            }.getOrDefault(false)
            if (matches) file.delete()
        }
    }

    private fun transition(from: OfflineDecisionContinuation, to: OfflineDecisionContinuation) {
        continuations.listFiles()?.forEach { file ->
            val matches = runCatching {
                val json = JSONObject(file.readText())
                json.optString("base_url") == from.baseUrl && json.optString("token") == from.token
            }.getOrDefault(false)
            if (matches) {
                atomicWrite(file) {
                    it.write(
                        JSONObject()
                            .put("base_url", to.baseUrl)
                            .put("token", to.token)
                            .put("stage", to.stage.wireValue)
                            .put("kind", to.kind)
                            .put("frame", to.frame)
                            .put("frame_count", to.frameCount)
                            .put("doc_type", to.docType)
                            .toString().toByteArray(),
                    )
                }
            }
        }
    }

    private fun atomicWrite(target: File, write: (java.io.FileOutputStream) -> Unit) {
        val temporary = File(target.parentFile, ".${target.name}.tmp-${UUID.randomUUID()}")
        try {
            temporary.outputStream().use(write)
            check(temporary.renameTo(target)) { "Could not commit queue file ${target.name}." }
        } finally {
            temporary.delete()
        }
    }

    // internal, not private: the JSON round-trip below is the only thing that
    // survives a process restart, and it had no test at all until the JVM suite
    // could reach it (the instrumented suite runs on no automated gate).
    internal data class QueueRecord(
        val id: String,
        val baseUrl: String,
        val token: String,
        val kind: String,
        val frame: Int,
        val docType: String?,
        val corners: List<Pair<Float, Float>>?,
        val stage: OfflineContinuationStage,
        val frameCount: Int?,
        val attempts: Int,
        val nextAttemptAt: Long,
        val payload: File,
    ) {
        val metadata: File get() = File(payload.parentFile!!.parentFile!!, "$id.json")

        fun json() = JSONObject()
            .put("id", id)
            .put("base_url", baseUrl)
            .put("token", token)
            .put("kind", kind)
            .put("frame", frame)
            .put("doc_type", docType)
            .put("corners", corners?.let { points -> JSONArray().apply { points.forEach { put(JSONArray().put(it.first).put(it.second)) } } })
            .put("stage", stage.wireValue)
            .put("frame_count", frameCount)
            .put("attempts", attempts)
            .put("next_attempt_at", nextAttemptAt)

        companion object {
            fun from(json: JSONObject, payload: File) = QueueRecord(
                id = json.getString("id"),
                baseUrl = json.getString("base_url"),
                token = json.getString("token"),
                kind = json.getString("kind"),
                frame = json.optInt("frame", 0),
                docType = json.optString("doc_type", "").ifEmpty { null },
                corners = json.optJSONArray("corners")?.let { points ->
                    (0 until points.length()).mapNotNull { index ->
                        points.optJSONArray(index)?.takeIf { it.length() >= 2 }?.let { it.getDouble(0).toFloat() to it.getDouble(1).toFloat() }
                    }
                },
                stage = OfflineContinuationStage.fromWire(if (json.has("stage")) json.optString("stage") else null),
                frameCount = if (json.has("frame_count") && !json.isNull("frame_count")) json.optInt("frame_count") else null,
                attempts = json.optInt("attempts", 0),
                nextAttemptAt = json.optLong("next_attempt_at", 0L),
                payload = payload,
            )
        }
    }

    internal sealed class ProcessResult {
        data object Success : ProcessResult()
        data object Retry : ProcessResult()
        data object Failure : ProcessResult()
    }

    companion object {
        internal const val WORK_NAME = "veritas-offline-upload"

        /**
         * Retry backoff: 10s doubling per attempt. The shift is capped at 8, so
         * the real ceiling is 2560s (~43 min) and the `60 * 60` guard never
         * binds. Pulled out of [defer] so the curve is assertable without a
         * Context — the base or either cap decides how long a queued upload sits
         * on a flaky 2G link, and nothing else in the SDK would notice a change.
         */
        internal fun backoffSeconds(attempts: Int): Long = min(60L * 60L, 10L * (1L shl min(attempts - 1, 8)))

        private fun defaultStage(kind: String): OfflineContinuationStage =
            if (kind == "selfie") OfflineContinuationStage.FACE else OfflineContinuationStage.EXTRACT
    }
}

sealed class OfflineContinuationResult {
    data class NeedsHostOperation(
        val continuation: OfflineDecisionContinuation,
        val faceChallenge: FaceResult.Challenge? = null,
    ) : OfflineContinuationResult()
    data class Pending(val continuation: OfflineDecisionContinuation, val status: String) : OfflineContinuationResult()
    data class Completed(val decision: FaceResult.Done) : OfflineContinuationResult()
    data class Failed(val continuation: OfflineDecisionContinuation, val error: Throwable) : OfflineContinuationResult()
}

class OfflineUploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        return when (OfflineUploadQueue(applicationContext).processPending()) {
            OfflineUploadQueue.ProcessResult.Success -> Result.success()
            OfflineUploadQueue.ProcessResult.Retry -> Result.retry()
            OfflineUploadQueue.ProcessResult.Failure -> Result.failure()
        }
    }
}
