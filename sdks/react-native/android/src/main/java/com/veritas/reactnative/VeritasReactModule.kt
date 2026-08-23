package com.veritas.reactnative

import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.modules.core.DeviceEventManagerModule.RCTDeviceEventEmitter
import com.veritas.sdk.JourneyClient
import android.app.Activity
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executors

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
    private var client: JourneyClient? = null

    override fun getName(): String = "VeritasNative"

    @ReactMethod
    fun start(options: ReadableMap, promise: Promise) {
        val token = options.getString("token")?.takeIf { it.isNotBlank() }
        val baseUrl = options.getString("baseURL")?.takeIf { it.isNotBlank() }
        if (token == null || baseUrl == null) {
            emitError("unavailable")
            promise.resolve(null)
            return
        }

        executor.execute {
            try {
                val journey = JourneyClient(baseUrl, token)
                client = journey
                val bootstrap = journey.bootstrap()
                emit("ready", mapOf("status" to bootstrap.status))
                bootstrap.steps.firstOrNull()?.let { emitStep(it) }
                if (options.hasKey("autoCapture") && options.getBoolean("autoCapture")) {
                    Handler(Looper.getMainLooper()).post {
                        val host = reactApplicationContext.currentActivity
                        if (host is Activity) {
                            CaptureActivity.launch(host, journey, bootstrap, this)
                        } else {
                            emitError("unavailable")
                        }
                    }
                }
                promise.resolve(null)
            } catch (_: Exception) {
                emitError("unavailable")
                promise.resolve(null)
            }
        }
    }

    @ReactMethod
    fun stop(promise: Promise) {
        client = null
        promise.resolve(null)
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
        val body = Arguments.createMap().apply {
            putString("type", type)
            payload.forEach { (key, value) -> putString(key, value) }
        }
        reactApplicationContext
            .getJSModule(RCTDeviceEventEmitter::class.java)
            .emit(EVENT_NAME, body)
    }

    override fun invalidate() {
        executor.shutdownNow()
        client = null
        super.invalidate()
    }

    private companion object {
        const val EVENT_NAME = "VeritasEvent"
    }
}
