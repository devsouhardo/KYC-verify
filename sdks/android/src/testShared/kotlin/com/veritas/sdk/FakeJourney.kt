package com.veritas.sdk

import java.io.BufferedInputStream
import java.net.ServerSocket
import java.util.concurrent.CopyOnWriteArrayList
import org.json.JSONObject

/**
 * A stand-in for the `/j/… ` surface: enough of it to drive the capture module
 * without a stack, and mutable so a test can move a threshold server-side and
 * watch the client's behavior follow.
 *
 * ponytail: a raw ServerSocket, ~50 lines. com.sun.net.httpserver is not in the
 * Android runtime, so an httpserver-based fake could not be shared with the
 * instrumented test — and the alternative is dragging a mock-web-server
 * dependency into an SDK that ships no HTTP client of its own.
 */
class FakeJourney(
    @Volatile var blurMin: Double = 180.0,
    @Volatile var glareMax: Double = 0.08,
) : AutoCloseable {
    private val server = ServerSocket(0)
    val baseUrl: String get() = "http://127.0.0.1:${server.localPort}"

    /** Every PUT that arrived: the signed headers and the bytes. */
    val uploads = CopyOnWriteArrayList<Upload>()

    /** `frame_count` of every `/j/face` call, in order. */
    val faceCalls = CopyOnWriteArrayList<Int>()

    /** What the next `/j/face` answers — script it to drive the challenge loop. */
    @Volatile
    var face: (Int) -> JSONObject = { approved() }

    @Volatile
    var sessionExpired: Boolean = false

    @Volatile
    var sessionStatus: String? = null

    /** Null keeps extract out-of-state; tests that reached document capture opt in. */
    @Volatile
    var extractStatus: String? = null

    /** Optional statuses consumed in order to exercise an async poll loop. */
    val sessionStatuses = CopyOnWriteArrayList<String>()

    data class Upload(val path: String, val headers: Map<String, String>, val body: ByteArray)

    private val thread = Thread {
        while (!server.isClosed) {
            try {
                server.accept().use { socket ->
                    val input = BufferedInputStream(socket.getInputStream())
                    val (request, headers) = readHead(input)
                    val (method, target) = request.split(" ").let { it[0] to it[1] }
                    val body = ByteArray(headers["content-length"]?.toInt() ?: 0).also {
                        var read = 0
                        while (read < it.size) {
                            val n = input.read(it, read, it.size - read)
                            if (n < 0) break
                            read += n
                        }
                    }
                    socket.getOutputStream().write(respond(method, target, headers, body))
                }
            } catch (_: Exception) {
                // A closed server or a client that hung up ends this connection only.
            }
        }
    }.apply { isDaemon = true; start() }

    private fun readHead(input: BufferedInputStream): Pair<String, Map<String, String>> {
        val lines = mutableListOf<String>()
        val line = StringBuilder()
        while (true) {
            val c = input.read()
            if (c < 0) break
            if (c == '\n'.code) {
                val text = line.toString().trim()
                line.setLength(0)
                if (text.isEmpty()) break
                lines += text
            } else if (c != '\r'.code) {
                line.append(c.toChar())
            }
        }
        val headers = lines.drop(1).mapNotNull { h ->
            h.split(":", limit = 2).takeIf { it.size == 2 }?.let { it[0].lowercase() to it[1].trim() }
        }.toMap()
        return (lines.firstOrNull() ?: "") to headers
    }

    private fun respond(method: String, target: String, headers: Map<String, String>, body: ByteArray): ByteArray {
        val path = target.substringBefore("?")
        val json = when {
            method == "GET" && path == "/j/session" -> JSONObject()
                .put("status", if (sessionExpired) "expired" else sessionStatuses.removeFirstOrNull() ?: sessionStatus ?: "doc_captured")
                .put("locale", "en")
                .put("documents", org.json.JSONArray().put("bd_nid_smart"))
                .put("steps", org.json.JSONArray().put("document").put("face"))
                .put("redirect_url", "")
                .put("quality", JSONObject().put("blur_min", blurMin).put("glare_max", glareMax))

            method == "POST" && path == "/j/upload-url" -> {
                val kind = JSONObject(body.decodeToString()).getString("kind")
                JSONObject()
                    .put("url", "/upload/$kind")
                    .put("path", "$kind.jpg")
                    .put("headers", JSONObject().put("x-goog-content-length-range", "0,8388608"))
            }

            method == "PUT" && path.startsWith("/upload/") -> {
                uploads += Upload(path, headers, body)
                JSONObject().put("ok", true)
            }

            method == "POST" && path == "/j/warmup" -> JSONObject().put("ok", true)

            method == "POST" && path == "/j/confirm" -> JSONObject().put("status", "face_pending")

            method == "POST" && path == "/j/extract" -> extractStatus
                ?.let { JSONObject().put("status", it) }
                ?: return error(409, "bad_state", "Cannot do that from this state.")

            method == "POST" && path == "/j/face" -> {
                val count = JSONObject(body.decodeToString()).getInt("frame_count")
                faceCalls += count
                face(count)
            }

            else -> return error(409, "bad_state", "Cannot do that from this state.")
        }
        return http(200, json.toString())
    }

    private fun error(status: Int, code: String, message: String) = http(
        status,
        JSONObject().put("error", JSONObject().put("code", code).put("message", message)).toString(),
    )

    private fun http(status: Int, body: String): ByteArray {
        val bytes = body.toByteArray()
        return ("HTTP/1.1 $status OK\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\n" +
            "Connection: close\r\n\r\n").toByteArray() + bytes
    }

    companion object {
        /** The shapes `/j/face` really returns (app/pipeline.py `_issue_challenge`). */
        fun approved(status: String = "approved") = JSONObject().put("status", status).put("redirect_url", "")

        fun challenge(prompt: String, reason: String? = null, observed: String? = null, expected: String? = null) =
            JSONObject().put("status", "challenge").put("prompt", prompt).also {
                if (reason != null) it.put("reason", reason).put("observed", observed).put("expected", expected)
            }
    }

    override fun close() {
        server.close()
        thread.interrupt()
    }
}
