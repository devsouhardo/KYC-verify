package com.veritas.sdk

/**
 * Event names and payloads are copy-exact with the Web SDK — see
 * sdks/README-contract.md. Capture itself lives in capture/ — DocumentCapture
 * (G8.2) and LivenessCapture (G8.3).
 */
sealed class VeritasEvent {
    data class Ready(val status: String) : VeritasEvent()
    data class Step(val name: String) : VeritasEvent()
    data class Completed(val status: String) : VeritasEvent()
    data class Error(val code: String) : VeritasEvent()
}

class VeritasSDK(val token: String) {
    companion object {
        const val VERSION = "0.1.0"
    }
}
