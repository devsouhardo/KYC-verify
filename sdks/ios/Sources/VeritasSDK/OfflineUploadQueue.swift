import Foundation

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

#if canImport(BackgroundTasks) && os(iOS)
import BackgroundTasks
#endif

/** A terminal event retained across process death for the host UI. */
public enum OfflineUploadEvent: Equatable, Sendable {
    case expiredSession(token: String)
    case terminalDecision(token: String, status: String)

    public var completedEvent: VeritasEvent {
        switch self {
        case .expiredSession: return .completed(status: "expired")
        case .terminalDecision(_, let status): return .completed(status: status)
        }
    }

    public var requiresReinvite: Bool {
        if case .expiredSession = self { return true }
        return false
    }
}

/// The operation a relaunched native coordinator must perform next.
public enum OfflineContinuationStage: String, Codable, Equatable, Sendable {
    case document
    case extract
    case confirm
    case face
    case decision
}

/// Session credentials and the next operation retained until completion.
public struct OfflineDecisionContinuation: Equatable, Sendable {
    public let baseURL: URL
    public let token: String
    public let stage: OfflineContinuationStage
    public let kind: String?
    public let frame: Int
    public let frameCount: Int?
    public let docType: String?

    public init(
        baseURL: URL,
        token: String,
        stage: OfflineContinuationStage = .decision,
        kind: String? = nil,
        frame: Int = 0,
        frameCount: Int? = nil,
        docType: String? = nil
    ) {
        self.baseURL = baseURL
        self.token = token
        self.stage = stage
        self.kind = kind
        self.frame = frame
        self.frameCount = frameCount
        self.docType = docType
    }

    fileprivate func with(stage: OfflineContinuationStage) -> OfflineDecisionContinuation {
        OfflineDecisionContinuation(
            baseURL: baseURL,
            token: token,
            stage: stage,
            kind: kind,
            frame: frame,
            frameCount: frameCount,
            docType: docType
        )
    }
}

public enum OfflineContinuationResult {
    case needsHostOperation(OfflineDecisionContinuation, faceChallenge: FaceChallenge? = nil)
    case pending(OfflineDecisionContinuation, status: String)
    case completed(FaceDecision)
    case failed(OfflineDecisionContinuation, Error)
}

public struct OfflineUploadSummary: Equatable, Sendable {
    public let uploaded: Int
    public let expired: Int
    public let remaining: Int

    public init(uploaded: Int, expired: Int, remaining: Int) {
        self.uploaded = uploaded
        self.expired = expired
        self.remaining = remaining
    }
}

/**
 * Durable upload storage for low-bandwidth journeys. Each item is an app-
 * private compressed JPEG plus a small Codable record; signed URLs are never
 * stored and are requested afresh after relaunch. BGTaskScheduler handles the
 * OS-owned retry window, while the persisted attempt time supplies exponential
 * backoff because BGProcessingTaskRequest has no backoff field.
 */
public final class OfflineUploadQueue: NSObject {
    /** Stable identifier hosts add to BGTaskSchedulerPermittedIdentifiers. */
    public static let defaultBackgroundTaskIdentifier = "com.veritas.sdk.offline-upload"

    private struct Point: Codable {
        let x: Double
        let y: Double
    }

    private struct Job: Codable {
        let id: String
        let baseURL: String
        let token: String
        let kind: String
        let frame: Int
        let docType: String?
        let corners: [Point]?
        let stage: OfflineContinuationStage
        let frameCount: Int?
        var attempts: Int
        var nextAttemptAt: Date

        init(
            id: String,
            baseURL: String,
            token: String,
            kind: String,
            frame: Int,
            docType: String?,
            corners: [Point]?,
            stage: OfflineContinuationStage,
            frameCount: Int?,
            attempts: Int,
            nextAttemptAt: Date
        ) {
            self.id = id
            self.baseURL = baseURL
            self.token = token
            self.kind = kind
            self.frame = frame
            self.docType = docType
            self.corners = corners
            self.stage = stage
            self.frameCount = frameCount
            self.attempts = attempts
            self.nextAttemptAt = nextAttemptAt
        }

        enum CodingKeys: String, CodingKey {
            case id, baseURL, token, kind, frame, docType, corners, stage, frameCount, attempts, nextAttemptAt
        }

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: CodingKeys.self)
            id = try values.decode(String.self, forKey: .id)
            baseURL = try values.decode(String.self, forKey: .baseURL)
            token = try values.decode(String.self, forKey: .token)
            kind = try values.decode(String.self, forKey: .kind)
            frame = try values.decodeIfPresent(Int.self, forKey: .frame) ?? 0
            docType = try values.decodeIfPresent(String.self, forKey: .docType)
            corners = try values.decodeIfPresent([Point].self, forKey: .corners)
            stage = try values.decodeIfPresent(OfflineContinuationStage.self, forKey: .stage)
                ?? (kind == "selfie" ? .face : .extract)
            frameCount = try values.decodeIfPresent(Int.self, forKey: .frameCount)
            attempts = try values.decodeIfPresent(Int.self, forKey: .attempts) ?? 0
            nextAttemptAt = try values.decodeIfPresent(Date.self, forKey: .nextAttemptAt) ?? .distantPast
        }
    }

    private struct Continuation: Codable {
        let baseURL: URL
        let token: String
        let stage: OfflineContinuationStage
        let kind: String?
        let frame: Int
        let frameCount: Int?
        let docType: String?

        init(
            baseURL: URL,
            token: String,
            stage: OfflineContinuationStage,
            kind: String?,
            frame: Int,
            frameCount: Int?,
            docType: String?
        ) {
            self.baseURL = baseURL
            self.token = token
            self.stage = stage
            self.kind = kind
            self.frame = frame
            self.frameCount = frameCount
            self.docType = docType
        }

        enum CodingKeys: String, CodingKey {
            case baseURL, token, stage, kind, frame, frameCount, docType
        }

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: CodingKeys.self)
            baseURL = try values.decode(URL.self, forKey: .baseURL)
            token = try values.decode(String.self, forKey: .token)
            kind = try values.decodeIfPresent(String.self, forKey: .kind)
            frame = try values.decodeIfPresent(Int.self, forKey: .frame) ?? 0
            frameCount = try values.decodeIfPresent(Int.self, forKey: .frameCount)
            docType = try values.decodeIfPresent(String.self, forKey: .docType)
            stage = try values.decodeIfPresent(OfflineContinuationStage.self, forKey: .stage) ?? .decision
        }
    }

    private let root: URL
    private let payloads: URL
    private let events: URL
    private let continuations: URL
    private let session: URLSession
    private let automaticScheduling: Bool
    private let schedulerOverride: ((Date?) -> Void)?
    private let lock = NSLock()
    private var draining = false

    #if canImport(BackgroundTasks) && os(iOS)
    private static let registrationLock = NSLock()
    private static var registeredTaskIdentifiers = Set<String>()
    private static var activeBackgroundQueues = [UUID: OfflineUploadQueue]()
    #endif

    #if canImport(BackgroundTasks) && os(iOS)
    private let backgroundTaskIdentifier: String?
    #endif

    public convenience init(
        client: JourneyClient,
        rootURL: URL? = nil,
        session: URLSession = .shared,
        automaticScheduling: Bool = true,
        scheduler: ((Date?) -> Void)? = nil
    ) {
        self.init(
            rootURL: rootURL,
            session: session,
            automaticScheduling: automaticScheduling,
            scheduler: scheduler,
            backgroundTaskIdentifier: Self.defaultBackgroundTaskIdentifier
        )
    }

    private init(
        rootURL: URL?,
        session: URLSession,
        automaticScheduling: Bool,
        scheduler: ((Date?) -> Void)?,
        backgroundTaskIdentifier: String?
    ) {
        let defaultRoot = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("VeritasSDK/upload-queue", isDirectory: true)
        let resolvedRoot = rootURL ?? defaultRoot
        self.root = resolvedRoot
        self.payloads = resolvedRoot.appendingPathComponent("payloads", isDirectory: true)
        self.events = resolvedRoot.appendingPathComponent("events", isDirectory: true)
        self.continuations = resolvedRoot.appendingPathComponent("continuations", isDirectory: true)
        self.session = session
        self.automaticScheduling = automaticScheduling
        self.schedulerOverride = scheduler
        #if canImport(BackgroundTasks) && os(iOS)
        self.backgroundTaskIdentifier = backgroundTaskIdentifier
        #endif
        super.init()
        try? FileManager.default.createDirectory(at: payloads, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: events, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: continuations, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var excludedRoot = resolvedRoot
        try? excludedRoot.setResourceValues(values)
    }

    /** Persist a compressed payload before asking the OS for background time. */
    @discardableResult
    public func enqueue(
        jpeg: Data,
        kind: String,
        frame: Int = 0,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        baseURL: URL,
        token: String,
        stage: OfflineContinuationStage = .extract,
        frameCount: Int? = nil
    ) throws -> String {
        let id = UUID().uuidString
        let payloadURL = payloads.appendingPathComponent("\(id).jpg")
        let metadataURL = root.appendingPathComponent("\(id).json")
        let job = Job(
            id: id,
            baseURL: baseURL.absoluteString,
            token: token,
            kind: kind,
            frame: frame,
            docType: docType,
            corners: corners?.map { Point(x: $0.0, y: $0.1) },
            stage: stage,
            frameCount: frameCount,
            attempts: 0,
            nextAttemptAt: .distantPast
        )
        do {
            // JourneyClient.putOrQueue performs the codec pass before this
            // method; keeping this layer byte-preserving avoids double lossy
            // encoding when a request falls back to disk.
            try jpeg.write(to: payloadURL, options: .atomic)
            try JSONEncoder().encode(job).write(to: metadataURL, options: .atomic)
            let continuation = Continuation(
                baseURL: baseURL,
                token: token,
                stage: stage,
                kind: kind,
                frame: frame,
                frameCount: frameCount,
                docType: docType
            )
            try JSONEncoder().encode(continuation).write(
                to: continuations.appendingPathComponent("\(id).json"), options: .atomic
            )
        } catch {
            try? FileManager.default.removeItem(at: payloadURL)
            try? FileManager.default.removeItem(at: metadataURL)
            try? FileManager.default.removeItem(at: continuations.appendingPathComponent("\(id).json"))
            throw error
        }
        if automaticScheduling { schedule() }
        return id
    }

    public var pendingCount: Int { jobs().count }

    /** Whether this persisted session still has bytes that must precede replay. */
    public func hasPendingUploads(for continuation: OfflineDecisionContinuation) -> Bool {
        jobs().contains {
            $0.token == continuation.token &&
                $0.baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) ==
                continuation.baseURL.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        }
    }

    /** Continuations survive queue drain and process death until completion. */
    public var decisionContinuations: [OfflineDecisionContinuation] {
        guard let files = try? FileManager.default.contentsOfDirectory(at: continuations, includingPropertiesForKeys: nil) else { return [] }
        var result: [OfflineDecisionContinuation] = []
        for file in files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            guard let data = try? Data(contentsOf: file),
                  let continuation = try? JSONDecoder().decode(Continuation.self, from: data) else { continue }
            let value = OfflineDecisionContinuation(
                baseURL: continuation.baseURL,
                token: continuation.token,
                stage: continuation.stage,
                kind: continuation.kind,
                frame: continuation.frame,
                frameCount: continuation.frameCount,
                docType: continuation.docType
            )
            if !result.contains(value) { result.append(value) }
        }
        return result
    }

    /**
     * Resume a persisted session's decision poll after relaunch. The callback
     * can be called from a background URLSession queue; the continuation is
     * removed only after a terminal server status is observed.
     */
    public func awaitDecision(
        _ continuation: OfflineDecisionContinuation,
        maxAttempts: Int = 30,
        interval: TimeInterval = 1,
        onPending: @escaping (String) -> Void = { _ in },
        completion: @escaping (Result<DecisionPoll, JourneyError>) -> Void
    ) {
        let client = JourneyClient(baseURL: continuation.baseURL, token: continuation.token, session: session)
        client.awaitDecision(maxAttempts: maxAttempts, interval: interval, onPending: onPending) { [weak self] result in
            if case .success(.completed) = result { self?.clearContinuation(continuation) }
            completion(result)
        }
    }

    /** One-shot events allow a relaunch to render expiry and request re-invite. */
    public func consumeEvents() -> [OfflineUploadEvent] {
        (try? FileManager.default.contentsOfDirectory(at: events, includingPropertiesForKeys: nil))?
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
            .compactMap { file in
                defer { try? FileManager.default.removeItem(at: file) }
                guard let data = try? Data(contentsOf: file),
                      let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let type = object["type"] as? String,
                      let token = object["token"] as? String else { return nil }
                if type == "expired" { return .expiredSession(token: token) }
                guard type == "completed", let status = object["status"] as? String else { return nil }
                return .terminalDecision(token: token, status: status)
            } ?? []
    }

    /** Drain due records in order; transient errors are retained for retry. */
    public func drain(completion: @escaping (Result<OfflineUploadSummary, JourneyError>) -> Void) {
        lock.lock()
        guard !draining else {
            lock.unlock()
            completion(.success(OfflineUploadSummary(uploaded: 0, expired: 0, remaining: pendingCount)))
            return
        }
        draining = true
        lock.unlock()
        drainNext(uploaded: 0, expired: 0, completion: completion)
    }

    /** Run the durable next operation after uploads have drained. */
    public func resume(
        _ continuation: OfflineDecisionContinuation,
        maxAttempts: Int = 30,
        interval: TimeInterval = 1,
        onPending: @escaping (OfflineDecisionContinuation, String) -> Void = { _, _ in },
        completion: @escaping (OfflineContinuationResult) -> Void
    ) {
        let client = JourneyClient(baseURL: continuation.baseURL, token: continuation.token, session: session)
        switch continuation.stage {
        case .document, .confirm:
            completion(.needsHostOperation(continuation))
        case .extract:
            client.extract { [weak self] result in
                guard let self else { completion(.failed(continuation, JourneyError.transport("Queue was released."))); return }
                switch result {
                case .failure(let error): completion(.failed(continuation, error))
                case .success(let object):
                    let status = object["status"] as? String ?? ""
                    if status == "face_pending" {
                        client.confirm { confirm in
                            switch confirm {
                            case .failure(let error): completion(.failed(continuation, error))
                            case .success:
                                let next = continuation.with(stage: .face)
                                self.transition(from: continuation, to: next)
                                completion(.needsHostOperation(next))
                            }
                        }
                    } else if JourneyClient.terminalStatuses.contains(status) {
                        completion(self.finishContinuation(continuation, status: status, redirectURL: nil))
                    } else {
                        completion(.pending(continuation, status: status))
                    }
                }
            }
        case .face:
            client.face(frameCount: continuation.frameCount ?? continuation.frame) { [weak self] result in
                guard let self else { completion(.failed(continuation, JourneyError.transport("Queue was released."))); return }
                switch result {
                case .failure(let error): completion(.failed(continuation, error))
                case .success(.done(let status, let redirectURL)):
                    completion(self.finishContinuation(continuation, status: status, redirectURL: redirectURL))
                case .success(.challenge(let prompt, let reason, let observed, let expected)):
                    completion(.needsHostOperation(
                        continuation,
                        faceChallenge: FaceChallenge(
                            prompt: prompt,
                            reason: reason,
                            observed: observed,
                            expected: expected
                        )
                    ))
                }
            }
        case .decision:
            client.awaitDecision(maxAttempts: maxAttempts, interval: interval, onPending: { status in
                onPending(continuation, status)
            }) { [weak self] result in
                guard let self else { completion(.failed(continuation, JourneyError.transport("Queue was released."))); return }
                switch result {
                case .failure(let error): completion(.failed(continuation, error))
                case .success(.completed(let status, let redirectURL)):
                    completion(self.finishContinuation(continuation, status: status, redirectURL: redirectURL))
                case .success(.pending): completion(.pending(continuation, status: "pending"))
                }
            }
        }
    }

    /** Advance a foreground-owned operation without dropping restart state. */
    @discardableResult
    public func advanceHostOperation(
        _ continuation: OfflineDecisionContinuation,
        to stage: OfflineContinuationStage,
        kind: String? = nil,
        frame: Int? = nil,
        frameCount: Int? = nil
    ) -> OfflineDecisionContinuation {
        let next = OfflineDecisionContinuation(
            baseURL: continuation.baseURL,
            token: continuation.token,
            stage: stage,
            kind: kind ?? continuation.kind,
            frame: frame ?? continuation.frame,
            frameCount: frameCount ?? continuation.frameCount,
            docType: continuation.docType
        )
        transition(from: continuation, to: next)
        return next
    }

    /** Persist and clear the terminal result produced by foreground host UI. */
    @discardableResult
    public func finishHostOperation(
        _ continuation: OfflineDecisionContinuation,
        status: String,
        redirectURL: URL? = nil
    ) -> OfflineContinuationResult {
        finishContinuation(continuation, status: status, redirectURL: redirectURL)
    }

    #if canImport(BackgroundTasks) && os(iOS)
    /**
     * Register the stable handler during AppDelegate launch. Repeated calls in
     * one process are idempotent. The task constructs and explicitly retains a
     * queue rooted at the same stable Application Support location as capture.
     */
    @available(iOS 13.0, *)
    @discardableResult
    @objc(registerBackgroundTask)
    public static func registerBackgroundTask() -> Bool {
        let identifier = defaultBackgroundTaskIdentifier
        Self.registrationLock.lock()
        if Self.registeredTaskIdentifiers.contains(identifier) {
            Self.registrationLock.unlock()
            return true
        }
        let registered = BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: nil) { task in
            guard let processing = task as? BGProcessingTask else {
                task.setTaskCompleted(success: false)
                return
            }
            let queue = OfflineUploadQueue(
                rootURL: nil,
                session: .shared,
                automaticScheduling: true,
                scheduler: nil,
                backgroundTaskIdentifier: identifier
            )
            let runID = UUID()
            Self.registrationLock.lock()
            Self.activeBackgroundQueues[runID] = queue
            Self.registrationLock.unlock()

            let completionLock = NSLock()
            var completed = false
            let finish: (Bool) -> Void = { success in
                completionLock.lock()
                guard !completed else { completionLock.unlock(); return }
                completed = true
                completionLock.unlock()
                Self.registrationLock.lock()
                Self.activeBackgroundQueues.removeValue(forKey: runID)
                Self.registrationLock.unlock()
                processing.setTaskCompleted(success: success)
            }
            processing.expirationHandler = { finish(false) }
            queue.drain { result in finish((try? result.get()) != nil) }
        }
        if registered { Self.registeredTaskIdentifiers.insert(identifier) }
        Self.registrationLock.unlock()
        return registered
    }
    #endif

    private func drainNext(
        uploaded: Int,
        expired: Int,
        completion: @escaping (Result<OfflineUploadSummary, JourneyError>) -> Void
    ) {
        guard let job = jobs().sorted(by: { $0.nextAttemptAt < $1.nextAttemptAt }).first else {
            finish(.success(OfflineUploadSummary(uploaded: uploaded, expired: expired, remaining: 0)), completion: completion)
            return
        }
        if job.nextAttemptAt > Date() {
            schedule(earliest: job.nextAttemptAt)
            finish(.success(OfflineUploadSummary(uploaded: uploaded, expired: expired, remaining: jobs().count)), completion: completion)
            return
        }

        guard let baseURL = URL(string: job.baseURL) else {
            finish(.failure(.invalidURL), completion: completion)
            return
        }
        let client = JourneyClient(baseURL: baseURL, token: job.token, session: session)
        client.bootstrap { [weak self] bootstrapResult in
            guard let self else { return }
            switch bootstrapResult {
            case .failure(let error): self.handle(error, job: job, uploaded: uploaded, expired: expired, completion: completion)
            case .success(let bootstrap) where bootstrap.status == "expired":
                self.expire(job)
                self.drainNext(uploaded: uploaded, expired: expired + 1, completion: completion)
            case .success:
                guard let data = try? Data(contentsOf: self.payloadURL(for: job)) else {
                    self.finish(.failure(.transport("The queued upload payload is missing.")), completion: completion)
                    return
                }
                let corners = job.corners?.map { ($0.x, $0.y) }
                client.uploadSlot(kind: job.kind, frame: job.frame, docType: job.docType, corners: corners) { slotResult in
                    switch slotResult {
                    case .failure(let error): self.handle(error, job: job, uploaded: uploaded, expired: expired, completion: completion)
                    case .success(let slot):
                        client.put(slot, jpeg: data) { putResult in
                            switch putResult {
                            case .failure(let error): self.handle(error, job: job, uploaded: uploaded, expired: expired, completion: completion)
                            case .success:
                                self.remove(job)
                                self.drainNext(uploaded: uploaded + 1, expired: expired, completion: completion)
                            }
                        }
                    }
                }
            }
        }
    }

    private func handle(
        _ error: JourneyError,
        job: Job,
        uploaded: Int,
        expired: Int,
        completion: @escaping (Result<OfflineUploadSummary, JourneyError>) -> Void
    ) {
        if error.isExpired {
            expire(job)
            drainNext(uploaded: uploaded, expired: expired + 1, completion: completion)
        } else {
            deferJob(job)
            finish(.failure(error), completion: completion)
        }
    }

    private func deferJob(_ job: Job) {
        var updated = job
        updated.attempts += 1
        let seconds = min(3600.0, 30.0 * pow(2.0, Double(min(updated.attempts - 1, 7))))
        updated.nextAttemptAt = Date().addingTimeInterval(seconds)
        try? JSONEncoder().encode(updated).write(to: metadataURL(for: updated), options: .atomic)
        schedule(earliest: updated.nextAttemptAt)
    }

    private func expire(_ job: Job) {
        remove(job)
        if let baseURL = URL(string: job.baseURL) {
            clearContinuation(OfflineDecisionContinuation(baseURL: baseURL, token: job.token))
        }
        let event = ["type": "expired", "token": job.token]
        let url = events.appendingPathComponent("\(job.id).json")
        if let data = try? JSONSerialization.data(withJSONObject: event) {
            try? data.write(to: url, options: .atomic)
        }
    }

    private func finish(
        _ result: Result<OfflineUploadSummary, JourneyError>,
        completion: @escaping (Result<OfflineUploadSummary, JourneyError>) -> Void
    ) {
        lock.lock()
        draining = false
        lock.unlock()
        completion(result)
    }

    private func jobs() -> [Job] {
        guard let files = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil) else { return [] }
        return files.filter { $0.pathExtension == "json" }.compactMap { file in
            guard let job = try? JSONDecoder().decode(Job.self, from: Data(contentsOf: file)) else { return nil }
            guard FileManager.default.fileExists(atPath: payloadURL(for: job).path) else {
                try? FileManager.default.removeItem(at: file)
                if let baseURL = URL(string: job.baseURL) {
                    clearContinuation(OfflineDecisionContinuation(baseURL: baseURL, token: job.token))
                }
                return nil
            }
            return job
        }
    }

    private func payloadURL(for job: Job) -> URL { payloads.appendingPathComponent("\(job.id).jpg") }
    private func metadataURL(for job: Job) -> URL { root.appendingPathComponent("\(job.id).json") }
    private func remove(_ job: Job) {
        try? FileManager.default.removeItem(at: payloadURL(for: job))
        try? FileManager.default.removeItem(at: metadataURL(for: job))
    }

    private func clearContinuation(_ continuation: OfflineDecisionContinuation) {
        guard let files = try? FileManager.default.contentsOfDirectory(at: continuations, includingPropertiesForKeys: nil) else { return }
        for file in files {
            guard let data = try? Data(contentsOf: file),
                  let stored = try? JSONDecoder().decode(Continuation.self, from: data) else { continue }
            if stored.baseURL == continuation.baseURL && stored.token == continuation.token {
                try? FileManager.default.removeItem(at: file)
            }
        }
    }

    private func transition(from: OfflineDecisionContinuation, to: OfflineDecisionContinuation) {
        guard let files = try? FileManager.default.contentsOfDirectory(at: continuations, includingPropertiesForKeys: nil) else { return }
        for file in files {
            guard let data = try? Data(contentsOf: file),
                  let stored = try? JSONDecoder().decode(Continuation.self, from: data),
                  stored.baseURL == from.baseURL,
                  stored.token == from.token else { continue }
            let next = Continuation(
                baseURL: to.baseURL,
                token: to.token,
                stage: to.stage,
                kind: to.kind,
                frame: to.frame,
                frameCount: to.frameCount,
                docType: to.docType
            )
            try? JSONEncoder().encode(next).write(to: file, options: .atomic)
        }
    }

    private func finishContinuation(
        _ continuation: OfflineDecisionContinuation,
        status: String,
        redirectURL: URL?
    ) -> OfflineContinuationResult {
        clearContinuation(continuation)
        let event: [String: Any] = [
            "type": "completed",
            "token": continuation.token,
            "status": status,
            "redirect_url": redirectURL?.absoluteString ?? ""
        ]
        if let data = try? JSONSerialization.data(withJSONObject: event) {
            try? data.write(to: events.appendingPathComponent("completed-" + UUID().uuidString + ".json"), options: .atomic)
        }
        return .completed(FaceDecision(status: status, redirectURL: redirectURL))
    }

    private func schedule(earliest: Date? = nil) {
        guard automaticScheduling else { return }
        if let schedulerOverride {
            schedulerOverride(earliest)
            return
        }
#if canImport(BackgroundTasks) && os(iOS)
        guard let identifier = backgroundTaskIdentifier else { return }
        let request = BGProcessingTaskRequest(identifier: identifier)
        request.requiresNetworkConnectivity = true
        request.earliestBeginDate = earliest
        try? BGTaskScheduler.shared.submit(request)
#endif
    }
}
