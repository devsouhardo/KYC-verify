package com.veritas.reactnative

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule.RCTDeviceEventEmitter
import com.veritas.sdk.JourneyClient
import com.veritas.sdk.OfflineContinuationResult
import com.veritas.sdk.OfflineContinuationStage
import com.veritas.sdk.OfflineDecisionContinuation
import com.veritas.sdk.OfflineUploadEvent
import com.veritas.sdk.OfflineUploadQueue
import android.app.Activity
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/**
 * React Native adapter for the Android native SDK.
 *
 * Capture screens stay native (DocumentCapture/LivenessCapture); this class
 * owns bootstrap, the optional example coordinator launch, and the event
 * translation boundary. The coordinator is opt-in so existing hosts keep the
 * original bootstrap-only behavior while the repository example can exercise
 * the complete native journey.
 */
class VeritasReactModule(context: ReactApplicationContext) :
    ReactContextBaseJavaModule(context) {
    private val executor = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var client: JourneyClient? = null
    private var offlineQueue: OfflineUploadQueue? = null
    private var connectivityCallback: ConnectivityManager.NetworkCallback? = null
    private var pendingRetry: Runnable? = null
    private val startGeneration = AtomicInteger(0)
    private var retryDelayMs = INITIAL_RETRY_DELAY_MS
    private var attemptInFlight = false
    private var captureClaimed = false
    @Volatile private var stopped = true

    override fun getName(): String = "VeritasNative"

    @ReactMethod
    fun start(options: ReadableMap, promise: Promise) {
        val generation = startGeneration.incrementAndGet()
        stopped = true
        val token = options.getString("token")?.takeIf { it.isNotBlank() }
        val baseUrl = options.getString("baseURL")?.takeIf { it.isNotBlank() }
        if (token == null || baseUrl == null) {
            stopped = true
            main.post {
                if (generation == startGeneration.get()) {
                    cancelAllRetries()
                    attemptInFlight = false
                    captureClaimed = false
                    client = null
                    offlineQueue = null
                    stopped = false
                    emitError("unavailable")
                }
                promise.resolve(null)
            }
            return
        }

        val resolved = AtomicBoolean(false)
        fun resolveOnce() {
            if (resolved.compareAndSet(false, true)) promise.resolve(null)
        }
        main.post {
            if (generation != startGeneration.get()) {
                resolveOnce()
                return@post
            }
            cancelAllRetries()
            attemptInFlight = false
            captureClaimed = false
            retryDelayMs = INITIAL_RETRY_DELAY_MS
            stopped = false
            val journey = JourneyClient(baseUrl, token)
            client = journey
            offlineQueue = OfflineUploadQueue(reactApplicationContext)
            val autoCapture = options.hasKey("autoCapture") && options.getBoolean("autoCapture")
            attemptStart(journey, autoCapture, generation, ::resolveOnce)
        }
    }

    private fun attemptStart(
        journey: JourneyClient,
        autoCapture: Boolean,
        generation: Int,
        resolveOnce: () -> Unit,
    ) {
        if (generation != startGeneration.get() || stopped || attemptInFlight) return
        attemptInFlight = true
        executor.execute {
            try {
                val bootstrap = journey.bootstrap()
                main.post {
                    if (generation != startGeneration.get()) return@post
                    emit("ready", mapOf("status" to bootstrap.status))
                    bootstrap.steps.firstOrNull()?.let { emitStep(it) }
                    resumeOffline(journey, bootstrap, autoCapture, generation) { outcome ->
                        if (generation != startGeneration.get()) return@resumeOffline
                        attemptInFlight = false
                        if (outcome.retryNeeded) {
                            scheduleBackoffRetry(journey, autoCapture, generation, resolveOnce)
                        } else if (autoCapture && !outcome.claimed) {
                            resetRetryState()
                            launchCapture(journey, bootstrap)
                        } else {
                            resetRetryState()
                        }
                        resolveOnce()
                    }
                }
            } catch (_: Exception) {
                main.post {
                    if (generation != startGeneration.get()) return@post
                    attemptInFlight = false
                    emitError("unavailable")
                    registerConnectivityRetry(journey, autoCapture, generation, resolveOnce)
                    resolveOnce()
                }
            }
        }
    }

    @ReactMethod
    fun stop(promise: Promise) {
        stopped = true
        val generation = startGeneration.incrementAndGet()
        main.post {
            if (generation != startGeneration.get()) {
                promise.resolve(null)
                return@post
            }
            attemptInFlight = false
            captureClaimed = false
            cancelAllRetries()
            retryDelayMs = INITIAL_RETRY_DELAY_MS
            client = null
            offlineQueue = null
            promise.resolve(null)
        }
    }

    /** Called by the native capture coordinator, never by applicant data. */
    fun emitStep(name: String) = emit("step", mapOf("name" to name))

    /** Called only after the native journey reaches its terminal decision. */
    fun emitCompleted(status: String) = emit("completed", mapOf("status" to status))

    /** Normalizes transport/camera failures to the Web SDK error contract. */
    fun emitError(code: String) = emit("error", mapOf("code" to code))

    @ReactMethod
    fun addListener(eventName: String) {
        // Required by NativeEventEmitter. Events are emitted through the
        // module's ReactContext; no listener bookkeeping is needed here.
        @Suppress("UNUSED_VARIABLE")
        val ignored = eventName
    }

    @ReactMethod
    fun removeListeners(count: Int) {
        @Suppress("UNUSED_VARIABLE")
        val ignored = count
    }

    private fun emit(type: String, payload: Map<String, String>) {
        if (stopped) return
        val body = Arguments.createMap().apply {
            putString("type", type)
            payload.forEach { (key, value) -> putString(key, value) }
        }
        reactApplicationContext
            .getJSModule(RCTDeviceEventEmitter::class.java)
            .emit(EVENT_NAME, body)
    }

    override fun invalidate() {
        stopped = true
        val generation = startGeneration.incrementAndGet()
        main.post {
            if (generation != startGeneration.get()) return@post
            attemptInFlight = false
            captureClaimed = false
            cancelAllRetries()
            retryDelayMs = INITIAL_RETRY_DELAY_MS
            client = null
            offlineQueue = null
        }
        executor.shutdownNow()
        super.invalidate()
    }

    private companion object {
        const val EVENT_NAME = "VeritasEvent"
        const val INITIAL_RETRY_DELAY_MS = 1_000L
        const val MAX_RETRY_DELAY_MS = 30_000L
    }

    /** Foreground handoff for jobs drained by WorkManager after a relaunch. */
    private fun resumeOffline(
        journey: JourneyClient,
        bootstrap: com.veritas.sdk.Bootstrap,
        autoCapture: Boolean,
        generation: Int,
        completion: (ResumeOutcome) -> Unit,
    ) {
        val queue = offlineQueue ?: run { main.post { completion(ResumeOutcome(false)) }; return }
        queue.drain { drained ->
            main.post {
                if (generation != startGeneration.get()) return@post
                queue.consumeEvents().forEach { event ->
                    when (event) {
                        is OfflineUploadEvent.ExpiredSession -> emitCompleted("expired")
                        is OfflineUploadEvent.TerminalDecision -> emitCompleted(event.status)
                    }
                }
                val continuation = selectContinuation(queue.decisionContinuations(), journey)
                if (continuation == null) {
                    completion(ResumeOutcome(false))
                    return@post
                }
                if (!drained || queue.hasPendingUploads(continuation)) {
                    // This session already owns a durable journey. Never launch
                    // a second consent/capture flow while WorkManager still has
                    // bytes to deliver.
                    completion(ResumeOutcome(claimed = true, retryNeeded = true))
                    return@post
                }
                queue.resume(continuation) { result ->
                    main.post {
                        if (generation != startGeneration.get()) return@post
                        var retryNeeded = false
                        when (result) {
                            is OfflineContinuationResult.Completed -> queue.consumeEvents().forEach { event ->
                                if (event is OfflineUploadEvent.TerminalDecision) emitCompleted(event.status)
                            }
                            is OfflineContinuationResult.NeedsHostOperation -> {
                                val next = result.continuation
                                emitStep(if (next.stage == OfflineContinuationStage.FACE) "selfie" else next.stage.wireValue)
                                if (autoCapture) {
                                    launchCapture(journey, bootstrap, next, result.faceChallenge)
                                }
                            }
                            is OfflineContinuationResult.Pending -> Unit
                            is OfflineContinuationResult.Failed -> {
                                emitError("unavailable")
                                retryNeeded = true
                            }
                        }
                        completion(ResumeOutcome(claimed = true, retryNeeded = retryNeeded))
                    }
                }
            }
        }
    }

    private fun launchCapture(
        journey: JourneyClient,
        bootstrap: com.veritas.sdk.Bootstrap,
        continuation: OfflineDecisionContinuation? = null,
        faceChallenge: com.veritas.sdk.FaceResult.Challenge? = null,
    ) {
        if (stopped || captureClaimed) return
        captureClaimed = true
        val host = reactApplicationContext.currentActivity
        if (host is Activity) {
            CaptureActivity.launch(host, journey, bootstrap, this, continuation, faceChallenge)
        } else {
            emitError("unavailable")
        }
    }

    private fun registerConnectivityRetry(
        journey: JourneyClient,
        autoCapture: Boolean,
        generation: Int,
        resolveOnce: () -> Unit,
    ) {
        if (generation != startGeneration.get() || connectivityCallback != null || pendingRetry != null || captureClaimed) return
        val manager = reactApplicationContext.getSystemService(ConnectivityManager::class.java) ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                main.post {
                    if (connectivityCallback !== this) return@post
                    cancelConnectivityRetry()
                    scheduleBackoffRetry(journey, autoCapture, generation, resolveOnce)
                }
            }
        }
        connectivityCallback = callback
        runCatching { manager.registerDefaultNetworkCallback(callback) }
            .onFailure { connectivityCallback = null }
    }

    private fun cancelConnectivityRetry() {
        val callback = connectivityCallback ?: return
        connectivityCallback = null
        val manager = reactApplicationContext.getSystemService(ConnectivityManager::class.java) ?: return
        runCatching { manager.unregisterNetworkCallback(callback) }
    }

    private fun scheduleBackoffRetry(
        journey: JourneyClient,
        autoCapture: Boolean,
        generation: Int,
        resolveOnce: () -> Unit,
    ) {
        if (generation != startGeneration.get() || pendingRetry != null || captureClaimed) return
        lateinit var retry: Runnable
        retry = Runnable {
            if (pendingRetry !== retry) return@Runnable
            pendingRetry = null
            if (generation == startGeneration.get()) {
                attemptStart(journey, autoCapture, generation, resolveOnce)
            }
        }
        pendingRetry = retry
        main.postDelayed(retry, retryDelayMs)
        retryDelayMs = (retryDelayMs * 2).coerceAtMost(MAX_RETRY_DELAY_MS)
    }

    private fun resetRetryState() {
        cancelAllRetries()
        retryDelayMs = INITIAL_RETRY_DELAY_MS
    }

    private fun cancelAllRetries() {
        pendingRetry?.let(main::removeCallbacks)
        pendingRetry = null
        cancelConnectivityRetry()
    }

    private fun selectContinuation(
        continuations: List<OfflineDecisionContinuation>,
        journey: JourneyClient,
    ): OfflineDecisionContinuation? = continuations
        .filter { it.token == journey.token && it.baseUrl.trimEnd('/') == journey.baseUrl.trimEnd('/') }
        .maxWithOrNull(compareBy<OfflineDecisionContinuation>({ stagePriority(it.stage) }, { it.frameCount ?: it.frame }))

    private fun stagePriority(stage: OfflineContinuationStage): Int = when (stage) {
        OfflineContinuationStage.DOCUMENT -> 1
        OfflineContinuationStage.EXTRACT -> 2
        OfflineContinuationStage.CONFIRM -> 3
        OfflineContinuationStage.FACE -> 4
        OfflineContinuationStage.DECISION -> 5
    }

    private data class ResumeOutcome(val claimed: Boolean, val retryNeeded: Boolean = false)

}
