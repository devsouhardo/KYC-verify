import Foundation

#if canImport(AVFoundation) && os(iOS)
import AVFoundation
#endif

public enum LivenessError: Error, Equatable, LocalizedError, Sendable {
    case cameraUnavailable
    case notConfigured
    case alreadyRunning
    case frameLimitExceeded
    case captureFailed(String)
    case uploadFailed(String)
    case uploadQueued

    public var errorDescription: String? {
        switch self {
        case .cameraUnavailable:
            return "The front camera is unavailable."
        case .notConfigured:
            return "The liveness camera is not configured."
        case .alreadyRunning:
            return "Liveness capture is already running."
        case .frameLimitExceeded:
            return "The liveness capture could not be completed."
        case .captureFailed(let message), .uploadFailed(let message):
            return message
        case .uploadQueued:
            return "Liveness capture is queued until the network returns."
        }
    }
}

/// The optional camera capability is an enhancement, never a requirement for
/// liveness. Every device has the same front-camera burst path; TrueDepth only
/// adds depth metadata when the device and capture session expose it.
public enum LivenessCameraCapability: String, Equatable, Sendable {
    case wideAngle
    case trueDepth
}

public struct FaceChallenge: Equatable, Sendable {
    public let prompt: String
    public let reason: String?
    public let observed: String?
    public let expected: String?

    public init(prompt: String, reason: String?, observed: String?, expected: String?) {
        self.prompt = prompt
        self.reason = reason
        self.observed = observed
        self.expected = expected
    }
}

public struct FaceDecision: Equatable, Sendable {
    public let status: String
    public let redirectURL: URL?

    public init(status: String, redirectURL: URL?) {
        self.status = status
        self.redirectURL = redirectURL
    }
}

/// Front-camera selfie burst and the active-liveness challenge loop. The loop
/// mirrors the web journey and Android SDK: a six-frame hold-still burst is
/// scored first, then each server prompt gets a ten-frame guided burst. Frame
/// indices and `/j/face` counts are cumulative across the whole session.
public final class LivenessCapture {
    public enum Phase: String, Equatable, Sendable {
        case holdStill = "hold_still"
        case turn
        case checking
    }

    public static let holdFrames = 6
    public static let holdIntervalMilliseconds: UInt64 = 250
    public static let challengeFrames = 10
    public static let challengeIntervalMilliseconds: UInt64 = 200
    public static let challengeLeadMilliseconds: UInt64 = 900
    public static let maxSelfieFrames = 64

    public let client: JourneyClient
    public let offlineQueue: OfflineUploadQueue

    #if canImport(AVFoundation) && os(iOS)
    public let cameraCapability: LivenessCameraCapability
    public var trueDepthAvailable: Bool { cameraCapability == .trueDepth }

    private let captureSession = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "com.veritas.sdk.liveness-session")
    private let captureQueue = DispatchQueue(label: "com.veritas.sdk.liveness-capture")
    private let uploadQueue = DispatchQueue(label: "com.veritas.sdk.liveness-upload", attributes: .concurrent)
    private let photoOutput = AVCapturePhotoOutput()
    private let depthOutput = AVCaptureDepthDataOutput()
    private var configured = false
    private var running = false
    private var photoDelegates: [PhotoDelegate] = []
    private let delegateLock = NSLock()
    #else
    /// Linux builds exercise the protocol and loop tests only; no camera is
    /// present, so the baseline capability is explicitly wide-angle.
    public let cameraCapability: LivenessCameraCapability = .wideAngle
    public let trueDepthAvailable = false
    private var running = false
    #endif

    public init(client: JourneyClient) {
        self.client = client
        self.offlineQueue = OfflineUploadQueue(client: client)
        #if canImport(AVFoundation) && os(iOS)
        cameraCapability = AVCaptureDevice.default(
            .builtInTrueDepthCamera,
            for: .video,
            position: .front
        ) == nil ? .wideAngle : .trueDepth
        #endif
    }

    /// The challenge loop is intentionally camera-free at this seam. It makes
    /// the state machine testable without weakening the device capture path.
    internal func run(
        initialFrameCount: Int = 0,
        initialChallenge: FaceChallenge? = nil,
        onPhase: (Phase, FaceChallenge?) -> Void,
        burst: (_ count: Int, _ base: Int, _ turn: Bool) throws -> Void
    ) throws -> FaceDecision {
        guard (0...Self.maxSelfieFrames).contains(initialFrameCount) else {
            throw LivenessError.frameLimitExceeded
        }
        var sent = initialFrameCount
        var challenge = initialChallenge
        if sent == 0 {
            onPhase(.holdStill, nil)
            try burst(Self.holdFrames, sent, false)
            sent += Self.holdFrames
        }

        while true {
            let result: FaceResult
            if let seeded = challenge {
                result = .challenge(
                    prompt: seeded.prompt,
                    reason: seeded.reason,
                    observed: seeded.observed,
                    expected: seeded.expected
                )
                challenge = nil
            } else {
                onPhase(.checking, nil)
                result = try face(frameCount: sent)
            }
            switch result {
            case .done(let status, let redirectURL):
                return FaceDecision(status: status, redirectURL: redirectURL)
            case .challenge(let prompt, let reason, let observed, let expected):
                guard sent + Self.challengeFrames <= Self.maxSelfieFrames else {
                    throw LivenessError.frameLimitExceeded
                }
                let challenge = FaceChallenge(
                    prompt: prompt,
                    reason: reason,
                    observed: observed,
                    expected: expected
                )
                onPhase(.turn, challenge)
                try burst(Self.challengeFrames, sent, true)
                sent += Self.challengeFrames
            }
        }
    }

    /// Configure the front camera. A TrueDepth input/depth output is selected
    /// when available; devices without it use the normal wide-angle camera and
    /// take the exact same liveness route.
    #if canImport(AVFoundation) && os(iOS)
    @available(iOS 14.0, macOS 10.15, *)
    public func configure() throws {
        guard !configured else { return }
        let device: AVCaptureDevice?
        if cameraCapability == .trueDepth {
            device = AVCaptureDevice.default(.builtInTrueDepthCamera, for: .video, position: .front)
        } else {
            device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .front)
        }
        guard let device,
              let input = try? AVCaptureDeviceInput(device: device) else {
            throw LivenessError.cameraUnavailable
        }

        try sessionQueue.sync {
            guard captureSession.canAddInput(input), captureSession.canAddOutput(photoOutput) else {
                throw LivenessError.cameraUnavailable
            }
            captureSession.beginConfiguration()
            captureSession.sessionPreset = .hd1280x720
            captureSession.addInput(input)
            captureSession.addOutput(photoOutput)
            photoOutput.isHighResolutionCaptureEnabled = true

            // Depth delivery is opportunistic. A simulator or older device can
            // still use the regular front-camera image with no special case in
            // the state machine.
            if cameraCapability == .trueDepth,
               captureSession.canAddOutput(depthOutput) {
                depthOutput.isFilteringEnabled = true
                captureSession.addOutput(depthOutput)
            }
            captureSession.commitConfiguration()
            configured = true
        }
        client.warmup { _ in }
    }

    /// A mirrored preview is what makes left/right prompts match the
    /// applicant's view, just like the hosted journey.
    @available(iOS 14.0, macOS 10.15, *)
    public func makePreviewLayer() -> AVCaptureVideoPreviewLayer {
        let layer = AVCaptureVideoPreviewLayer(session: captureSession)
        layer.videoGravity = .resizeAspectFill
        if let connection = layer.connection, connection.isVideoMirroringSupported {
            connection.isVideoMirrored = true
        }
        return layer
    }

    @available(iOS 14.0, macOS 10.15, *)
    public func start(
        initialFrameCount: Int = 0,
        initialChallenge: FaceChallenge? = nil,
        onPhase: @escaping (Phase, FaceChallenge?) -> Void,
        onResult: @escaping (Result<FaceDecision, Error>) -> Void
    ) {
        guard configured else {
            onResult(.failure(LivenessError.notConfigured))
            return
        }
        sessionQueue.sync {
            guard !running else {
                DispatchQueue.main.async { onResult(.failure(LivenessError.alreadyRunning)) }
                return
            }
            running = true
            if !captureSession.isRunning { captureSession.startRunning() }
        }

        captureQueue.async { [weak self] in
            guard let self else { return }
            let result = Result {
                try self.run(
                    initialFrameCount: initialFrameCount,
                    initialChallenge: initialChallenge,
                    onPhase: { phase, challenge in
                        DispatchQueue.main.async { onPhase(phase, challenge) }
                    },
                    burst: { count, base, turn in
                        try self.shootBurst(count: count, base: base, turn: turn)
                    }
                )
            }
            self.sessionQueue.sync { self.running = false }
            DispatchQueue.main.async { onResult(result) }
        }
    }

    @available(iOS 14.0, macOS 10.15, *)
    public func stop() {
        sessionQueue.async { [captureSession] in
            if captureSession.isRunning { captureSession.stopRunning() }
        }
    }

    @available(iOS 14.0, macOS 10.15, *)
    public func release() {
        stop()
        sessionQueue.sync {
            captureSession.inputs.forEach { captureSession.removeInput($0) }
            captureSession.outputs.forEach { captureSession.removeOutput($0) }
            configured = false
            running = false
        }
    }

    private func shootBurst(count: Int, base: Int, turn: Bool) throws {
        if turn { Thread.sleep(forTimeInterval: Double(Self.challengeLeadMilliseconds) / 1000) }
        let interval = turn ? Self.challengeIntervalMilliseconds : Self.holdIntervalMilliseconds
        let group = DispatchGroup()
        let failure = FailureBox()
        let queued = FailureBox()

        for index in 0..<count {
            let started = DispatchTime.now().uptimeNanoseconds
            let jpeg = try shoot()
            let frame = base + index
            group.enter()
            uploadQueue.async { [weak self] in
                defer { group.leave() }
                guard let self else { return }
                var buffer = jpeg
                defer {
                    buffer.resetBytes(in: buffer.startIndex..<buffer.endIndex)
                    buffer.removeAll(keepingCapacity: false)
                }
                do {
                    let semaphore = DispatchSemaphore(value: 0)
                    var result: Result<UploadDisposition, JourneyError>?
                    self.client.putOrQueue(kind: "selfie", frame: frame, jpeg: buffer, queue: self.offlineQueue,
                                           stage: .face, frameCount: base + count) {
                        result = $0
                        semaphore.signal()
                    }
                    guard semaphore.wait(timeout: .now() + 60) == .success else {
                        throw LivenessError.uploadFailed("The liveness upload timed out.")
                    }
                    switch try result?.get() {
                    case .queued: queued.set(LivenessError.uploadQueued)
                    case .uploaded, .none: break
                    }
                } catch {
                    failure.set(error)
                }
            }
            let elapsed = (DispatchTime.now().uptimeNanoseconds - started) / 1_000_000
            let wait = interval > elapsed ? interval - elapsed : 0
            if wait > 0 { Thread.sleep(forTimeInterval: Double(wait) / 1000) }
        }
        group.wait()
        if let error = failure.get() { throw error }
        if queued.get() != nil { throw LivenessError.uploadQueued }
    }

    private func shoot() throws -> Data {
        for _ in 0..<3 {
            let jpeg = try captureJPEG()
            if !CaptureQuality.isBlack(jpeg) { return jpeg }
            Thread.sleep(forTimeInterval: 0.15)
        }
        return try captureJPEG()
    }

    private func captureJPEG() throws -> Data {
        let semaphore = DispatchSemaphore(value: 0)
        var result: Result<Data, Error>?
        let delegate = PhotoDelegate { value in
            result = value
            semaphore.signal()
        }
        delegateLock.lock()
        photoDelegates.append(delegate)
        delegateLock.unlock()
        let settings = AVCapturePhotoSettings(format: [AVVideoCodecKey: AVVideoCodecType.jpeg])
        settings.isHighResolutionPhotoEnabled = true
        photoOutput.capturePhoto(with: settings, delegate: delegate)

        guard semaphore.wait(timeout: .now() + 15) == .success else {
            remove(delegate)
            throw LivenessError.captureFailed("The front camera did not respond.")
        }
        remove(delegate)
        return try result?.get() ?? {
            throw LivenessError.captureFailed("The camera returned no image.")
        }()
    }

    private func remove(_ delegate: PhotoDelegate) {
        delegateLock.lock()
        photoDelegates.removeAll { $0 === delegate }
        delegateLock.unlock()
    }

    private func uploadSlot(kind: String, frame: Int) throws -> UploadSlot {
        let semaphore = DispatchSemaphore(value: 0)
        var result: Result<UploadSlot, JourneyError>?
        client.uploadSlot(kind: kind, frame: frame) {
            result = $0
            semaphore.signal()
        }
        guard semaphore.wait(timeout: .now() + 60) == .success else {
            throw LivenessError.uploadFailed("The liveness upload slot timed out.")
        }
        return try result?.get() ?? {
            throw LivenessError.uploadFailed("The liveness upload slot was empty.")
        }()
    }

    private func put(_ slot: UploadSlot, jpeg: Data) throws {
        let semaphore = DispatchSemaphore(value: 0)
        var result: Result<Void, JourneyError>?
        client.put(slot, jpeg: jpeg) {
            result = $0
            semaphore.signal()
        }
        guard semaphore.wait(timeout: .now() + 60) == .success else {
            throw LivenessError.uploadFailed("The liveness upload timed out.")
        }
        do {
            try result?.get()
        } catch {
            throw error
        }
    }

    #else

    public func configure() throws { throw LivenessError.cameraUnavailable }
    public func start(
        onPhase: @escaping (Phase, FaceChallenge?) -> Void,
        onResult: @escaping (Result<FaceDecision, Error>) -> Void
    ) {
        _ = onPhase
        onResult(.failure(LivenessError.cameraUnavailable))
    }
    public func stop() {}
    public func release() {}

    #endif

    private func face(frameCount: Int) throws -> FaceResult {
        let semaphore = DispatchSemaphore(value: 0)
        var result: Result<FaceResult, JourneyError>?
        client.face(frameCount: frameCount) {
            result = $0
            semaphore.signal()
        }
        guard semaphore.wait(timeout: .now() + 300) == .success else {
            throw LivenessError.uploadFailed("The liveness check timed out.")
        }
        return try result?.get() ?? {
            throw LivenessError.uploadFailed("The liveness response was empty.")
        }()
    }
}

public func promptMessage(_ prompt: String) -> String {
    switch prompt {
    case "turn_left": return "Turn your head to the LEFT"
    case "turn_right": return "Turn your head to the RIGHT"
    default: return "Follow the on-screen prompt"
    }
}

/// Applicant-facing correction for a re-issued challenge. Internal reason
/// values never appear in the UI; unknown reasons intentionally return nil.
public func challengeGuidance(_ challenge: FaceChallenge) -> String? {
    let direction = challenge.prompt == "turn_left" ? "left" : "right"
    switch challenge.reason {
    case "wrong_direction":
        return "You turned \(challenge.observed ?? "the other way") but we asked for \(challenge.expected ?? direction). This time turn \(direction)."
    case "no_turn":
        return "We didn't see your head turn. Turn clearly to the \(direction), then look back at the camera."
    case "no_face":
        return "We couldn't see your face. Keep it inside the circle in good light."
    case "multiple_faces":
        return "Make sure only you are in the frame."
    default:
        return nil
    }
}

private final class FailureBox {
    private let lock = NSLock()
    private var value: Error?

    func set(_ error: Error) {
        lock.lock()
        if value == nil { value = error }
        lock.unlock()
    }

    func get() -> Error? {
        lock.lock()
        defer { lock.unlock() }
        return value
    }
}

#if canImport(AVFoundation) && os(iOS)
private final class PhotoDelegate: NSObject, AVCapturePhotoCaptureDelegate {
    let completion: (Result<Data, Error>) -> Void

    init(completion: @escaping (Result<Data, Error>) -> Void) {
        self.completion = completion
    }

    func photoOutput(
        _ output: AVCapturePhotoOutput,
        didFinishProcessingPhoto photo: AVCapturePhoto,
        error: Error?
    ) {
        if let error {
            completion(.failure(error))
        } else if let data = photo.fileDataRepresentation() {
            completion(.success(data))
        } else {
            completion(.failure(LivenessError.captureFailed("The camera could not encode a JPEG.")))
        }
    }
}
#endif
