import Foundation

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Errors from the session-token journey surface. A `409` is deliberately
/// normalized to `bad_state`, matching the shared mobile contract.
public enum JourneyError: Error, Equatable, LocalizedError, Sendable {
    case invalidURL
    case transport(String)
    case invalidResponse
    case http(status: Int, code: String, message: String)
    case invalidPayload(String)

    public var errorDescription: String? {
        switch self {
        case .invalidURL: return "The journey URL is invalid."
        case .transport(let message): return message
        case .invalidResponse: return "The journey returned an invalid response."
        case .http(_, _, let message): return message
        case .invalidPayload(let message): return message
        }
    }

    public var statusCode: Int? {
        if case .http(let status, _, _) = self { return status }
        return nil
    }

    public var code: String? {
        if case .http(_, let code, _) = self { return code }
        return nil
    }
}

public enum UploadDisposition: Equatable, Sendable {
    case uploaded
    case queued(id: String)
}

public enum DecisionPoll: Equatable, Sendable {
    case pending(status: String)
    case completed(status: String, redirectURL: URL?)
}

/// The `/j/*` HTTP client. The session token is the only credential that
/// reaches the app; customer API keys never belong in an SDK process.
public final class JourneyClient {
    public let baseURL: URL
    public let token: String
    private let session: URLSession

    public init(baseURL: URL, token: String, session: URLSession = .shared) {
        self.baseURL = baseURL.absoluteString.hasSuffix("/")
            ? baseURL
            : URL(string: baseURL.absoluteString + "/") ?? baseURL
        self.token = token
        self.session = session
    }

    /// `GET /j/session`: drives the native flow and capture quality gate.
    public func bootstrap(completion: @escaping (Result<Bootstrap, JourneyError>) -> Void) {
        guard let url = endpoint("j/session", query: ["token": token]) else {
            completion(.failure(.invalidURL)); return
        }
        request(method: "GET", url: url, body: nil) { result in
            completion(result.flatMap { self.decodeBootstrap($0) })
        }
    }

    /// `POST /j/consent` — required before camera access/upload.
    public func consent(completion: @escaping (Result<String, JourneyError>) -> Void) {
        post("j/consent", body: ["token": token]) { result in
            completion(result.flatMap { self.status(from: $0) })
        }
    }

    /// Warm the face service while the applicant is capturing documents.
    public func warmup(completion: @escaping (Result<Void, JourneyError>) -> Void) {
        post("j/warmup", body: ["token": token]) { result in
            completion(result.map { _ in () })
        }
    }

    /// `POST /j/upload-url`, including optional detected document corners.
    public func uploadSlot(
        kind: String,
        frame: Int = 0,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        completion: @escaping (Result<UploadSlot, JourneyError>) -> Void
    ) {
        var body: [String: Any] = ["token": token, "kind": kind, "frame": frame]
        if let docType { body["doc_type"] = docType }
        if let corners {
            body["corners"] = corners.map { [$0.0, $0.1] }
        }
        post("j/upload-url", body: body) { result in
            completion(result.flatMap { self.decodeUploadSlot(from: $0) })
        }
    }

    /// PUT bytes to the returned signed URL. Every returned signed header is
    /// copied verbatim; changing one can invalidate the signature.
    public func put(
        _ slot: UploadSlot,
        jpeg: Data,
        completion: @escaping (Result<Void, JourneyError>) -> Void
    ) {
        var request = URLRequest(url: slot.url)
        request.httpMethod = "PUT"
        request.timeoutInterval = 30
        request.setValue("image/jpeg", forHTTPHeaderField: "Content-Type")
        for (name, value) in slot.headers {
            request.setValue(value, forHTTPHeaderField: name)
        }
        request.httpBody = jpeg
        requestTask(request, completion: completion)
    }

    /** Compress and upload now, or persist for the BGTaskScheduler retry path. */
    public func putOrQueue(
        kind: String,
        frame: Int = 0,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        jpeg: Data,
        queue: OfflineUploadQueue,
        stage: OfflineContinuationStage? = nil,
        frameCount: Int? = nil,
        completion: @escaping (Result<UploadDisposition, JourneyError>) -> Void
    ) {
        let compressed = UploadCompression.jpeg(jpeg, kind: kind)
        uploadSlot(kind: kind, frame: frame, docType: docType, corners: corners) { [weak self] slotResult in
            guard let self else { return }
            switch slotResult {
            case .failure(let error) where error.isRetryable || error.isExpired:
                do {
                    let id = try queue.enqueue(jpeg: compressed, kind: kind, frame: frame, docType: docType,
                                               corners: corners, baseURL: self.baseURL, token: self.token,
                                               stage: stage ?? (kind == "selfie" ? .face : .extract), frameCount: frameCount)
                    completion(.success(.queued(id: id)))
                } catch {
                    completion(.failure(.transport("The upload could not be queued.")))
                }
            case .failure(let error): completion(.failure(error))
            case .success(let slot):
                put(slot, jpeg: compressed) { result in
                    switch result {
                    case .success: completion(.success(.uploaded))
                    case .failure(let error) where error.isRetryable || error.isExpired:
                        do {
                            let id = try queue.enqueue(jpeg: compressed, kind: kind, frame: frame, docType: docType,
                                                       corners: corners, baseURL: self.baseURL, token: self.token,
                                                       stage: stage ?? (kind == "selfie" ? .face : .extract), frameCount: frameCount)
                            completion(.success(.queued(id: id)))
                        } catch {
                            completion(.failure(.transport("The upload could not be queued.")))
                        }
                    case .failure(let error): completion(.failure(error))
                    }
                }
            }
        }
    }

    public func extract(completion: @escaping (Result<[String: Any], JourneyError>) -> Void) {
        post("j/extract", body: ["token": token], completion: completion)
    }

    /// `POST /j/confirm`; edited values remain nested under `edits`.
    public func confirm(
        edits: [String: String] = [:],
        completion: @escaping (Result<String, JourneyError>) -> Void
    ) {
        post("j/confirm", body: ["token": token, "edits": edits]) { result in
            completion(result.flatMap { self.status(from: $0) })
        }
    }

    public func face(
        frameCount: Int,
        completion: @escaping (Result<FaceResult, JourneyError>) -> Void
    ) {
        post("j/face", body: ["token": token, "frame_count": frameCount]) { result in
            completion(result.flatMap { self.decodeFaceResult(from: $0) })
        }
    }

    /** Poll server-owned state after a queued upload has been delivered. */
    public func pollDecision(completion: @escaping (Result<DecisionPoll, JourneyError>) -> Void) {
        bootstrap { result in
            completion(result.map { boot in
                if Self.terminalStatuses.contains(boot.status) {
                    return .completed(status: boot.status, redirectURL: boot.redirectURL)
                }
                return .pending(status: boot.status)
            })
        }
    }

    /** Bounded callback poll; call again after relaunch when it remains pending. */
    public func awaitDecision(
        maxAttempts: Int = 30,
        interval: TimeInterval = 1,
        onPending: @escaping (String) -> Void = { _ in },
        completion: @escaping (Result<DecisionPoll, JourneyError>) -> Void
    ) {
        func next(_ attempt: Int) {
            pollDecision { result in
                switch result {
                case .failure: completion(result)
                case .success(.completed): completion(result)
                case .success(.pending(let status)) where attempt + 1 < maxAttempts:
                    onPending(status)
                    DispatchQueue.global().asyncAfter(deadline: .now() + interval) { next(attempt + 1) }
                case .success(.pending(let status)):
                    onPending(status)
                    completion(.failure(.transport("The verification decision is still pending.")))
                }
            }
        }
        guard maxAttempts > 0 else {
            completion(.failure(.transport("The verification decision is still pending.")))
            return
        }
        next(0)
    }

    public func abandon(completion: @escaping (Result<String, JourneyError>) -> Void) {
        post("j/abandon", body: ["token": token]) { result in
            completion(result.flatMap { self.status(from: $0) })
        }
    }

    // Async conveniences are available on the same minimum OS as the native
    // URLSession async APIs, while callbacks keep the package usable on iOS 14.
    @available(iOS 15.0, macOS 12.0, *)
    public func bootstrap() async throws -> Bootstrap {
        try await withCheckedThrowingContinuation { continuation in
            bootstrap { continuation.resume(with: $0) }
        }
    }

    @available(iOS 15.0, macOS 12.0, *)
    public func uploadSlot(
        kind: String,
        frame: Int = 0,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil
    ) async throws -> UploadSlot {
        try await withCheckedThrowingContinuation { continuation in
            uploadSlot(kind: kind, frame: frame, docType: docType, corners: corners) {
                continuation.resume(with: $0)
            }
        }
    }

    @available(iOS 15.0, macOS 12.0, *)
    public func put(_ slot: UploadSlot, jpeg: Data) async throws {
        try await withCheckedThrowingContinuation { continuation in
            put(slot, jpeg: jpeg) { continuation.resume(with: $0) }
        }
    }

    private func endpoint(_ path: String, query: [String: String] = [:]) -> URL? {
        guard let url = URL(string: path, relativeTo: baseURL)?.absoluteURL else { return nil }
        guard !query.isEmpty else { return url }
        var components = URLComponents(url: url, resolvingAgainstBaseURL: false)
        components?.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
        return components?.url
    }

    private func post(
        _ path: String,
        body: [String: Any],
        completion: @escaping (Result<[String: Any], JourneyError>) -> Void
    ) {
        guard let url = endpoint(path) else { completion(.failure(.invalidURL)); return }
        guard JSONSerialization.isValidJSONObject(body),
              let data = try? JSONSerialization.data(withJSONObject: body) else {
            completion(.failure(.invalidPayload("The request body could not be encoded."))); return
        }
        request(method: "POST", url: url, body: data) { result in
            completion(result.flatMap { data in
                guard let object = try? JSONSerialization.jsonObject(with: data),
                      let dictionary = object as? [String: Any] else {
                    return .failure(.invalidPayload("The journey returned invalid JSON."))
                }
                return .success(dictionary)
            })
        }
    }

    private func request(
        method: String,
        url: URL,
        body: Data?,
        completion: @escaping (Result<Data, JourneyError>) -> Void
    ) {
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = 30
        if body != nil {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        requestTask(request, completion: completion)
    }

    private func requestTask(
        _ request: URLRequest,
        completion: @escaping (Result<Void, JourneyError>) -> Void
    ) {
        session.dataTask(with: request) { data, response, error in
            if let error {
                completion(.failure(.transport(error.localizedDescription)))
                return
            }
            guard let response = response as? HTTPURLResponse else {
                completion(.failure(.invalidResponse)); return
            }
            let body = data ?? Data()
            guard (200..<300).contains(response.statusCode) else {
                completion(.failure(self.httpError(status: response.statusCode, body: body)))
                return
            }
            completion(.success(()))
        }.resume()
    }

    private func requestTask(
        _ request: URLRequest,
        completion: @escaping (Result<Data, JourneyError>) -> Void
    ) {
        session.dataTask(with: request) { data, response, error in
            if let error {
                completion(.failure(.transport(error.localizedDescription))); return
            }
            guard let response = response as? HTTPURLResponse else {
                completion(.failure(.invalidResponse)); return
            }
            let body = data ?? Data()
            guard (200..<300).contains(response.statusCode) else {
                completion(.failure(self.httpError(status: response.statusCode, body: body))); return
            }
            completion(.success(body))
        }.resume()
    }

    private func httpError(status: Int, body: Data) -> JourneyError {
        let object = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let detail = object?["error"] as? [String: Any]
        let code = (detail?["code"] as? String)?.isEmpty == false
            ? detail?["code"] as! String
            : (status == 409 ? "bad_state" : "unavailable")
        let message = detail?["message"] as? String ?? "Request failed (\(status))."
        return .http(status: status, code: code, message: message)
    }

    private func decodeObject(_ data: Data) -> Result<[String: Any], JourneyError> {
        guard let object = try? JSONSerialization.jsonObject(with: data),
              let dictionary = object as? [String: Any] else {
            return .failure(.invalidPayload("The journey returned invalid JSON."))
        }
        return .success(dictionary)
    }

    private func decodeBootstrap(_ data: Data) -> Result<Bootstrap, JourneyError> {
        decodeObject(data).flatMap { object in
            guard let status = object["status"] as? String else {
                return .failure(.invalidPayload("The bootstrap response has no status."))
            }
            let qualityObject = object["quality"] as? [String: Any]
            let quality: QualityPolicy?
            if let qualityObject,
               let blurMin = qualityObject["blur_min"] as? Double,
               let glareMax = qualityObject["glare_max"] as? Double {
                quality = QualityPolicy(blurMin: blurMin, glareMax: glareMax)
            } else {
                quality = nil
            }
            return .success(Bootstrap(
                status: status,
                locale: object["locale"] as? String ?? "en",
                documents: object["documents"] as? [String] ?? [],
                steps: object["steps"] as? [String] ?? [],
                redirectURL: (object["redirect_url"] as? String).flatMap { $0.isEmpty ? nil : URL(string: $0) },
                quality: quality
            ))
        }
    }

    private func decodeUploadSlot(from object: [String: Any]) -> Result<UploadSlot, JourneyError> {
        guard let rawURL = object["url"] as? String,
              let url = URL(string: rawURL, relativeTo: baseURL)?.absoluteURL,
              let path = object["path"] as? String else {
            return .failure(.invalidPayload("The upload slot is incomplete."))
        }
        let headers = object["headers"] as? [String: String] ?? [:]
        return .success(UploadSlot(url: url, path: path, headers: headers))
    }

    private func status(from object: [String: Any]) -> Result<String, JourneyError> {
        guard let status = object["status"] as? String else {
            return .failure(.invalidPayload("The response has no status."))
        }
        return .success(status)
    }

    private func decodeFaceResult(from object: [String: Any]) -> Result<FaceResult, JourneyError> {
        guard let status = object["status"] as? String else {
            return .failure(.invalidPayload("The face response has no status."))
        }
        if status != "challenge" {
            let redirect = (object["redirect_url"] as? String).flatMap { $0.isEmpty ? nil : URL(string: $0) }
            return .success(.done(status: status, redirectURL: redirect))
        }
        guard let prompt = object["prompt"] as? String else {
            return .failure(.invalidPayload("The face challenge has no prompt."))
        }
        return .success(.challenge(
            prompt: prompt,
            reason: object["reason"] as? String,
            observed: object["observed"] as? String,
            expected: object["expected"] as? String
        ))
    }

    public static let terminalStatuses: Set<String> = ["approved", "review", "declined", "expired", "abandoned_consent", "canceled"]
}

public struct Bootstrap: Equatable, Sendable {
    public let status: String
    public let locale: String
    public let documents: [String]
    public let steps: [String]
    public let redirectURL: URL?
    public let quality: QualityPolicy?

    public init(status: String, locale: String, documents: [String], steps: [String], redirectURL: URL?, quality: QualityPolicy?) {
        self.status = status
        self.locale = locale
        self.documents = documents
        self.steps = steps
        self.redirectURL = redirectURL
        self.quality = quality
    }
}

public struct UploadSlot: Equatable, Sendable {
    public let url: URL
    public let path: String
    public let headers: [String: String]

    public init(url: URL, path: String, headers: [String: String] = [:]) {
        self.url = url
        self.path = path
        self.headers = headers
    }
}

public enum FaceResult: Equatable, Sendable {
    case done(status: String, redirectURL: URL?)
    case challenge(prompt: String, reason: String?, observed: String?, expected: String?)
}

public extension JourneyError {
    var isExpired: Bool {
        guard case .http(let status, let code, _) = self else { return false }
        return status == 410 || code == "expired" || code == "session_expired"
    }

    var isRetryable: Bool {
        switch self {
        case .transport, .invalidResponse: return true
        case .http(let status, let code, _):
            return status == 408 || status == 429 || status >= 500 || code == "unavailable"
        case .invalidURL, .invalidPayload: return false
        }
    }
}
