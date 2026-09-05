import Foundation
import XCTest
@testable import VeritasSDK

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
#if canImport(CoreGraphics)
import CoreGraphics
#endif
#if canImport(ImageIO)
import ImageIO
#endif
#if canImport(UniformTypeIdentifiers)
import UniformTypeIdentifiers
#endif

@available(macOS 10.15, iOS 14.0, *)
final class VeritasSDKTests: XCTestCase {
    private var fake: FakeJourneyServer!
    private var client: JourneyClient!

    override func setUp() {
        super.setUp()
        fake = FakeJourneyServer()
        FakeJourneyURLProtocol.server = fake
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [FakeJourneyURLProtocol.self]
        let session = URLSession(configuration: configuration)
        client = JourneyClient(baseURL: URL(string: "http://fake.local")!, token: "tok_test", session: session)
    }

    override func tearDown() {
        FakeJourneyURLProtocol.server = nil
        fake = nil
        client = nil
        super.tearDown()
    }

    func testInitHoldsTokenAndCreatesJourneyClient() {
        let sdk = VeritasSDK(token: "tok_test")
        XCTAssertEqual(sdk.token, "tok_test")
        XCTAssertEqual(VeritasSDK.version, "0.2.0")
        XCTAssertEqual(sdk.journeyClient(baseURL: URL(string: "http://fake.local")!).token, "tok_test")
    }

    func testBlurredFrameRejectedAndSharpFrameAccepted() {
        let policy = QualityPolicy(blurMin: 180, glareMax: 0.08)
        let blurred = lumaFrame(sharp: false)
        let sharp = lumaFrame(sharp: true)

        let rejected = CaptureQuality.measureLuma(blurred, width: 640, height: 480, rowStride: 640, policy: policy)
        XCTAssertFalse(rejected.ok)
        XCTAssertEqual(rejected.warnings, [.blur])

        let accepted = CaptureQuality.measureLuma(sharp, width: 640, height: 480, rowStride: 640, policy: policy)
        XCTAssertTrue(accepted.ok, "sharp frame should pass, was \(accepted)")
        XCTAssertGreaterThan(accepted.blurVariance, policy.blurMin)
    }

    func testGlareAndPaddedRowsMatchAndroidArithmetic() {
        let policy = QualityPolicy(blurMin: 180, glareMax: 0.08)
        var glared = lumaFrame(sharp: true)
        for y in 0..<(480 / 5) {
            for x in 0..<640 { glared[y * 640 + x] = 255 }
        }
        let glare = CaptureQuality.measureLuma(glared, width: 640, height: 480, rowStride: 640, policy: policy)
        XCTAssertTrue(glare.warnings.contains(.glare))

        let direct = CaptureQuality.measureLuma(lumaFrame(sharp: true), width: 640, height: 480,
                                                rowStride: 640, policy: policy)
        var padded = [UInt8](repeating: 0, count: (640 + 32) * 480)
        let sharp = lumaFrame(sharp: true)
        for y in 0..<480 {
            padded.replaceSubrange(y * 672..<(y * 672 + 640), with: sharp[y * 640..<(y * 640 + 640)])
        }
        let withStride = CaptureQuality.measureLuma(padded, width: 640, height: 480,
                                                     rowStride: 672, policy: policy)
        XCTAssertEqual(direct.blurVariance, withStride.blurVariance)
    }

    func testQualityThresholdsComeFromBootstrapAndChangeVerdict() throws {
        let first = try bootstrap()
        let frame = lumaFrame(sharp: true)
        let loose = CaptureQuality.measureLuma(frame, width: 640, height: 480, rowStride: 640, policy: first.quality!)
        XCTAssertTrue(loose.ok)

        fake.quality = QualityPolicy(blurMin: loose.blurVariance + 1, glareMax: 0.08)
        let second = try bootstrap()
        XCTAssertEqual(second.quality, fake.quality)
        let strict = CaptureQuality.measureLuma(frame, width: 640, height: 480, rowStride: 640, policy: second.quality!)
        XCTAssertFalse(strict.ok)
        XCTAssertEqual(strict.warnings, [.blur])
    }

    func testSharpJPEGUploadLandsAtFakeGCSAndBufferIsPurged() throws {
#if !canImport(CoreGraphics) || !canImport(ImageIO)
        throw XCTSkip("JPEG upload integration runs on the iOS/ImageIO target")
#else
        let boot = try bootstrap()
        let capture = DocumentCapture(client: client, policy: boot.quality)
        let jpeg = try makeJPEG(sharp: true)
        let temporary = FileManager.default.temporaryDirectory
            .appendingPathComponent("veritas-ios-capture-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: temporary, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: temporary) }

        let result: Result<Quality, Error> = waitForResult { done in
            capture.upload(kind: "doc-front", jpeg: jpeg, docType: "bd_nid_smart", completion: done)
        }
        let quality = try result.get()
        XCTAssertTrue(quality.ok, "sharp JPEG should pass, was \(quality)")
        XCTAssertEqual(fake.uploads["doc-front"], UploadCompression.jpeg(jpeg, kind: "doc-front"))
        XCTAssertEqual(fake.lastUploadHeaders["X-Test-Signed"], "preserve-me")
        XCTAssertTrue(capture.lastBufferWasPurged)

        // PUT is the upload confirmation; the later journey confirm is still
        // exercised so the full capture-to-confirm path stays explicit.
        _ = try waitForJourneyResult { done in client.confirm(completion: done) }
        let residual = try FileManager.default.contentsOfDirectory(at: temporary, includingPropertiesForKeys: nil)
            .filter { ["jpg", "jpeg"].contains($0.pathExtension.lowercased()) }
        XCTAssertTrue(residual.isEmpty, "no captured image may survive: \(residual)")
#endif
    }

    func testLivenessChallengeReissuesFreshPromptAndPreservesFrameSequence() throws {
        fake.faceResponses = [
            .challenge(prompt: "turn_left", reason: nil, observed: nil, expected: nil),
            .challenge(prompt: "turn_right", reason: "wrong_direction", observed: "left", expected: "left"),
            .done(status: "review", redirectURL: nil),
        ]
        let capture = LivenessCapture(client: client)
        var phases: [(LivenessCapture.Phase, FaceChallenge?)] = []
        var frames: [Int] = []
        let decision = try capture.run(
            onPhase: { phases.append(($0, $1)) },
            burst: { count, base, _ in
                for index in 0..<count {
                    let frame = base + index
                    frames.append(frame)
                    let slot = try self.waitForJourneyResult { done in
                        self.client.uploadSlot(kind: "selfie", frame: frame, completion: done)
                    }
                    _ = try self.waitForJourneyResult { done in
                        self.client.put(slot, jpeg: Data([0xff, 0xd8, 0xff]), completion: done)
                    }
                }
            }
        )

        XCTAssertEqual(decision.status, "review")
        XCTAssertEqual(frames, Array(0..<26))
        XCTAssertEqual(fake.faceCalls, [6, 16, 26])
        XCTAssertEqual(
            phases.map { $0.0 },
            [.holdStill, .checking, .turn, .checking, .turn, .checking]
        )
        let prompts = phases.compactMap { $0.1 }
        XCTAssertEqual(prompts.map(\.prompt), ["turn_left", "turn_right"])
        XCTAssertNil(prompts[0].reason)
        XCTAssertEqual(prompts[1].reason, "wrong_direction")
        XCTAssertEqual(fake.uploads.count, 26)
    }

    func testPersistedChallengeContinuesAtNextFrameWithoutRepeatingHoldStill() throws {
        fake.faceResponses = [.done(status: "review", redirectURL: nil)]
        let capture = LivenessCapture(client: client)
        var frames: [Int] = []
        var phases: [(LivenessCapture.Phase, FaceChallenge?)] = []
        let decision = try capture.run(
            initialFrameCount: 6,
            initialChallenge: FaceChallenge(prompt: "turn_left", reason: nil, observed: nil, expected: nil),
            onPhase: { phases.append(($0, $1)) },
            burst: { count, base, _ in frames.append(contentsOf: base..<(base + count)) }
        )

        XCTAssertEqual(decision.status, "review")
        XCTAssertEqual(frames, Array(6..<16))
        XCTAssertEqual(fake.faceCalls, [16])
        XCTAssertEqual(phases.map(\.0), [.turn, .checking])
        XCTAssertEqual(phases.first?.1?.prompt, "turn_left")
    }

    func testLivenessStopsBeforeSelfieFrameCeiling() throws {
        fake.faceResponses = Array(repeating: .challenge(prompt: "turn_left", reason: nil, observed: nil, expected: nil), count: 10)
        let capture = LivenessCapture(client: client)
        XCTAssertThrowsError(try capture.run(onPhase: { _, _ in }, burst: { count, base, _ in
            for index in 0..<count {
                let frame = base + index
                let slot = try self.waitForJourneyResult { done in
                    self.client.uploadSlot(kind: "selfie", frame: frame, completion: done)
                }
                _ = try self.waitForJourneyResult { done in
                    self.client.put(slot, jpeg: Data([0xff, 0xd8, 0xff]), completion: done)
                }
            }
        })) { error in
            XCTAssertEqual(error as? LivenessError, .frameLimitExceeded)
        }
        XCTAssertLessThanOrEqual(fake.uploads.count, LivenessCapture.maxSelfieFrames)
    }

    func testApplicantGuidanceNeverExposesScoresOrInternalReasons() {
        XCTAssertEqual(promptMessage("turn_left"), "Turn your head to the LEFT")
        let challenge = FaceChallenge(prompt: "turn_right", reason: "wrong_direction", observed: "right", expected: "left")
        let guidance = challengeGuidance(challenge)
        XCTAssertEqual(guidance, "You turned right but we asked for left. This time turn right.")
        XCTAssertFalse(guidance?.contains("wrong_direction") == true)
    }

    func testNonTrueDepthCameraUsesWideAngleCapability() throws {
        let capture = LivenessCapture(client: client)
        // The Simulator has no front camera at all, so this always passed there
        // regardless of what it claims to assert. On real hardware the capability
        // genuinely depends on the device: skip rather than fail on a TrueDepth
        // (Face ID) iPhone, where .trueDepth is the correct detection.
        try XCTSkipIf(capture.trueDepthAvailable, "device has a TrueDepth front camera")
        XCTAssertFalse(capture.trueDepthAvailable)
        XCTAssertEqual(capture.cameraCapability, .wideAngle)
    }

    /// The only test here that speaks to a real `/j` — every other one talks to
    /// the hand-written FakeJourneyServer, so a field or status rename breaks the
    /// SDK with every gate green. Nothing in this body needs iOS: JourneyClient
    /// has no platform fences, `makeJPEG` falls back to a base64 still without
    /// ImageIO, and `LivenessCapture.run` is the deliberately camera-free seam —
    /// so unfencing it is what lets the Linux container on crabbox run the iOS
    /// SDK against compose for the first time.
    ///
    /// Opt in by env rather than defaulting to localhost: the default is why
    /// `xcodebuild test` on a clean Mac failed for a reason unrelated to the
    /// diff, and a gate that fails for unrelated reasons is one everybody skips.
    func testLivenessFlowAgainstDevLocalReachesDecision() throws {
        guard let apiString = ProcessInfo.processInfo.environment["VERITAS_IOS_API_URL"] else {
            throw XCTSkip("set VERITAS_IOS_API_URL to run against a live stack")
        }
        let apiURL = try XCTUnwrap(URL(string: apiString))
        let apiKey = ProcessInfo.processInfo.environment["VERITAS_IOS_API_KEY"] ?? "vk_test_localdevlocaldevlocal000"

        let token = try mintLiveToken(apiURL: apiURL, apiKey: apiKey, reference: "ios-e2e-challenge")
        let liveClient = JourneyClient(baseURL: apiURL, token: token)
        _ = try waitForJourneyResult { done in liveClient.consent(completion: done) }
        let jpeg = try makeJPEG(sharp: true)
        for kind in ["doc-front", "doc-back"] {
            let slot = try waitForJourneyResult { done in
                liveClient.uploadSlot(kind: kind, docType: "bd_nid_smart", completion: done)
            }
            _ = try waitForJourneyResult { done in liveClient.put(slot, jpeg: jpeg, completion: done) }
        }
        let extracted = try waitForJourneyResult { done in liveClient.extract(completion: done) }
        XCTAssertEqual(extracted["status"] as? String, "face_pending")
        _ = try waitForJourneyResult { done in liveClient.confirm(completion: done) }

        let liveness = LivenessCapture(client: liveClient)
        var prompts: [FaceChallenge] = []
        let decision = try liveness.run(
            onPhase: { _, challenge in if let challenge { prompts.append(challenge) } },
            burst: { count, base, _ in
                for index in 0..<count {
                    let frame = base + index
                    let slot = try self.waitForJourneyResult { done in
                        liveClient.uploadSlot(kind: "selfie", frame: frame, completion: done)
                    }
                    _ = try self.waitForJourneyResult { done in
                        liveClient.put(slot, jpeg: jpeg, completion: done)
                    }
                }
            }
        )
        XCTAssertTrue(["approved", "review", "declined"].contains(decision.status), "unexpected decision: \(decision.status)")
        XCTAssertFalse(prompts.isEmpty, "the challenge fixture must exercise the active-liveness prompt")
    }

    func testRejectedJPEGNeverRequestsAnUpload() throws {
#if !canImport(CoreGraphics) || !canImport(ImageIO)
        throw XCTSkip("JPEG quality decode runs on the iOS/ImageIO target")
#else
        let capture = DocumentCapture(client: client, policy: try bootstrap().quality)
        let jpeg = try makeJPEG(sharp: false)
        let result: Result<Quality, Error> = waitForResult { done in
            capture.upload(kind: "doc-front", jpeg: jpeg, completion: done)
        }
        let quality = try result.get()
        XCTAssertFalse(quality.ok)
        XCTAssertEqual(quality.warnings, [.blur])
        XCTAssertTrue(fake.uploads.isEmpty)
        XCTAssertTrue(capture.lastBufferWasPurged)
#endif
    }

    func testJourneyClientMapsConflictToBadState() throws {
        fake.conflict = true
        do {
            _ = try bootstrap()
            XCTFail("bootstrap should fail")
        } catch let error as JourneyError {
            XCTAssertEqual(error, .http(status: 409, code: "bad_state", message: "Already advanced."))
        }
    }

    func testOfflineQueueSurvivesQueueRecreationAndDrainsCompressedPayload() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-queue-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let payload = Data([0xff, 0xd8, 0xff, 0x01, 0x02])
        let first = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try first.enqueue(jpeg: payload, kind: "doc-front", baseURL: client.baseURL, token: client.token)
        XCTAssertEqual(first.pendingCount, 1)

        // A new queue instance models a killed process and relaunch: metadata
        // and payload are read from the same app-private directory.
        let relaunched = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        XCTAssertEqual(relaunched.pendingCount, 1)
        let result = waitForQueueDrain(relaunched)
        XCTAssertEqual(try result.get().uploaded, 1)
        XCTAssertEqual(relaunched.pendingCount, 0)
        XCTAssertEqual(fake.uploads["doc-front"], payload)
    }

    func testExpiredQueueItemEmitsCompletedExpiredAndRequiresReinvite() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-expired-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        fake.sessionStatus = "expired"
        let queue = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try queue.enqueue(jpeg: Data([0xff, 0xd8, 0xff]), kind: "doc-front", baseURL: client.baseURL, token: client.token)
        _ = try waitForQueueDrain(queue).get()
        let event = try XCTUnwrap(queue.consumeEvents().first)
        XCTAssertEqual(event, .expiredSession(token: client.token))
        XCTAssertEqual(event.completedEvent, .completed(status: "expired"))
        XCTAssertTrue(event.requiresReinvite)
    }

    func testPersistedContinuationPollsUntilTerminalAfterQueueRecreation() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-decision-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        fake.sessionStatuses = ["doc_captured", "doc_captured", "approved"]
        let first = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try first.enqueue(jpeg: Data([0xff, 0xd8, 0xff]), kind: "doc-front", baseURL: client.baseURL, token: client.token)
        let relaunched = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try waitForQueueDrain(relaunched).get()
        let continuation = try XCTUnwrap(relaunched.decisionContinuations.first)
        XCTAssertEqual(continuation.stage, .extract)
        XCTAssertEqual(continuation.kind, "doc-front")

        // A third queue object models a killed/relaunched host. Its persisted
        // continuation drives pending -> terminal polling asynchronously.
        let resumed = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        var pendingStatuses: [String] = []
        let result = waitForPersistedDecision(resumed, continuation: continuation) { status in
            pendingStatuses.append(status)
        }
        XCTAssertEqual(result, .completed(status: "approved", redirectURL: nil))
        XCTAssertEqual(pendingStatuses, ["doc_captured"])
        XCTAssertTrue(resumed.decisionContinuations.isEmpty)
    }

    func testDrainedContinuationResumesDecisionAndPersistsTerminalEvent() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-resume-(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        fake.sessionStatuses = ["doc_captured", "approved"]
        let first = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try first.enqueue(
            jpeg: Data([0xff, 0xd8, 0xff]),
            kind: "doc-front",
            baseURL: client.baseURL,
            token: client.token,
            stage: .decision
        )
        let relaunched = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        XCTAssertEqual(try waitForQueueDrain(relaunched).get().uploaded, 1)
        let continuation = try XCTUnwrap(relaunched.decisionContinuations.first)
        XCTAssertEqual(continuation.stage, .decision)

        let expectation = expectation(description: "continuation resumed")
        var outcome: OfflineContinuationResult?
        relaunched.resume(continuation, maxAttempts: 1, interval: 0.01) { result in
            outcome = result
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        guard case .completed(let decision) = outcome else {
            return XCTFail("expected a terminal resumed decision, got \(String(describing: outcome))")
        }
        XCTAssertEqual(decision.status, "approved")
        XCTAssertTrue(relaunched.consumeEvents().contains { event in
            if case .terminalDecision(_, let status) = event { return status == "approved" }
            return false
        })
    }

    func testFailedImmediateUploadReturnsQueuedWithFaceContinuation() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-queued-face-(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 0.2
        let queue = OfflineUploadQueue(
            client: client,
            rootURL: root,
            session: URLSession(configuration: configuration),
            automaticScheduling: false
        )
        let unreachable = JourneyClient(baseURL: URL(string: "http://127.0.0.1:1")!, token: client.token,
                                        session: URLSession(configuration: configuration))
        let expectation = expectation(description: "failed upload queued")
        var disposition: Result<UploadDisposition, JourneyError>?
        unreachable.putOrQueue(
            kind: "selfie",
            frame: 5,
            jpeg: Data([0xff, 0xd8, 0xff]),
            queue: queue,
            stage: .face,
            frameCount: 6
        ) {
            disposition = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        guard case .success(.queued) = disposition else {
            return XCTFail("expected a durable queued disposition, got \(String(describing: disposition))")
        }
        let continuation = try XCTUnwrap(queue.decisionContinuations.first)
        XCTAssertEqual(continuation.stage, .face)
        XCTAssertEqual(continuation.frame, 5)
        XCTAssertEqual(continuation.frameCount, 6)
    }

    func testFirstDocumentSideDrainRequiresHostReplayForRemainingSide() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-document-replay-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let queue = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try queue.enqueue(
            jpeg: Data([0xff, 0xd8, 0xff]),
            kind: "doc-front",
            docType: "bd_nid_smart",
            baseURL: client.baseURL,
            token: client.token,
            stage: .document
        )
        XCTAssertEqual(try waitForQueueDrain(queue).get().uploaded, 1)
        let continuation = try XCTUnwrap(queue.decisionContinuations.first)
        let expectation = expectation(description: "document replay requested")
        var outcome: OfflineContinuationResult?
        queue.resume(continuation) {
            outcome = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        guard case .needsHostOperation(let replay, faceChallenge: nil) = outcome else {
            return XCTFail("expected document host replay, got \(String(describing: outcome))")
        }
        XCTAssertEqual(replay.kind, "doc-front")
        XCTAssertEqual(replay.docType, "bd_nid_smart")
        queue.advanceHostOperation(replay, to: .extract, kind: "doc-back")
        let relaunched = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        XCTAssertEqual(relaunched.decisionContinuations.first?.stage, .extract)
        XCTAssertEqual(relaunched.decisionContinuations.first?.kind, "doc-back")
    }

    func testExtractContinuationResumesFaceAndPersistsTerminalEvent() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("veritas-extract-resume-(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        fake.sessionStatuses = ["doc_captured"]
        let queue = OfflineUploadQueue(client: client, rootURL: root, session: clientSession(), automaticScheduling: false)
        _ = try queue.enqueue(
            jpeg: Data([0xff, 0xd8, 0xff]),
            kind: "doc-front",
            baseURL: client.baseURL,
            token: client.token,
            stage: .extract
        )
        XCTAssertEqual(try waitForQueueDrain(queue).get().uploaded, 1)
        let extract = try XCTUnwrap(queue.decisionContinuations.first)

        let firstExpectation = expectation(description: "extract resumed")
        var first: OfflineContinuationResult?
        queue.resume(extract) { result in
            first = result
            firstExpectation.fulfill()
        }
        wait(for: [firstExpectation], timeout: 5)
        guard case .needsHostOperation(let face, _) = first else {
            return XCTFail("expected face handoff after extract, got \(String(describing: first))")
        }
        XCTAssertEqual(face.stage, .face)

        let terminalExpectation = expectation(description: "face resumed")
        var terminal: OfflineContinuationResult?
        queue.resume(face) { result in
            terminal = result
            terminalExpectation.fulfill()
        }
        wait(for: [terminalExpectation], timeout: 5)
        guard case .completed(let decision) = terminal else {
            return XCTFail("expected terminal face decision, got \(String(describing: terminal))")
        }
        XCTAssertEqual(decision.status, "approved")
        XCTAssertTrue(queue.consumeEvents().contains { event in
            if case .terminalDecision(_, let status) = event { return status == "approved" }
            return false
        })
    }

    private func bootstrap() throws -> Bootstrap {
        try waitForJourneyResult { done in client.bootstrap(completion: done) }
    }

    private func clientSession() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [FakeJourneyURLProtocol.self]
        return URLSession(configuration: configuration)
    }

    private func waitForQueueDrain(_ queue: OfflineUploadQueue) -> Result<OfflineUploadSummary, JourneyError> {
        let expectation = expectation(description: "offline queue drain")
        var result: Result<OfflineUploadSummary, JourneyError>!
        queue.drain {
            result = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        return result
    }

    private func waitForPersistedDecision(
        _ queue: OfflineUploadQueue,
        continuation: OfflineDecisionContinuation,
        onPending: @escaping (String) -> Void
    ) -> DecisionPoll {
        let expectation = expectation(description: "decision poll")
        var result: Result<DecisionPoll, JourneyError>?
        queue.awaitDecision(continuation, maxAttempts: 3, interval: 0.01, onPending: onPending) {
            result = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        guard let result else { return .pending(status: "missing") }
        return (try? result.get()) ?? .pending(status: "missing")
    }

    private func lumaFrame(sharp: Bool) -> [UInt8] {
        let width = 640
        let height = 480
        if sharp {
            return (0..<(width * height)).map { index in
                (((index % width) / 2 + (index / width) / 2) % 2 == 0) ? 20 : 220
            }
        }
        return (0..<(width * height)).map { index in UInt8(60 + (index % width) * 100 / width) }
    }

    private func makeJPEG(sharp: Bool) throws -> Data {
#if canImport(CoreGraphics) && canImport(ImageIO)
        let width = 1280
        let height = 800
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(data: nil, width: width, height: height,
                                      bitsPerComponent: 8, bytesPerRow: 0,
                                      space: colorSpace, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            throw CaptureError.imageEncodingFailed
        }
        context.setFillColor(CGColor(gray: 225.0 / 255.0, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        if sharp {
            context.setFillColor(CGColor(gray: 0, alpha: 1))
            for y in stride(from: 0, to: height, by: 8) {
                context.fill(CGRect(x: 0, y: y, width: width, height: 4))
            }
        } else {
            for x in 0..<width {
                let value = CGFloat(60 + x * 100 / width) / 255.0
                context.setFillColor(CGColor(gray: value, alpha: 1))
                context.fill(CGRect(x: x, y: 0, width: 1, height: height))
            }
        }
        guard let image = context.makeImage() else { throw CaptureError.imageEncodingFailed }
        let destinationData = NSMutableData()
#if canImport(UniformTypeIdentifiers)
        let jpegType = UTType.jpeg.identifier as CFString
#else
        let jpegType = "public.jpeg" as CFString
#endif
        guard let destination = CGImageDestinationCreateWithData(destinationData, jpegType, 1, nil) else {
            throw CaptureError.imageEncodingFailed
        }
        CGImageDestinationAddImage(destination, image, [kCGImageDestinationLossyCompressionQuality: 0.82] as CFDictionary)
        guard CGImageDestinationFinalize(destination) else { throw CaptureError.imageEncodingFailed }
        return destinationData as Data
#else
        let encoded = sharp
            ? "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/wAALCAAwAEABAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/AMr/AIVX/wBW6/8Al5//AGdH/Cq/+rdf/Lz/APs6P+FV/wDVuv8A5ef/ANnR/wAKr/6t1/8ALz/+zo/4VX/1br/5ef8A9nR/wqv/AKt1/wDLz/8As6P+FV/9W6/+Xn/9nR/wqv8A6t1/8vP/AOzo/wCFV/8AVuv/AJef/wBnR/wqv/q3X/y8/wD7Oj/hVf8A1br/AOXn/wDZ0f8ACq/+rdf/AC8//s6P+FV/9W6/+Xn/APZ0f8Kr/wCrdf8Ay8//ALOj/hVf/Vuv/l5//Z0f8Kr/AOrdf/Lz/wDs6P8AhVf/AFbr/wCXn/8AZ0f8Kr/6t1/8vP8A+zo/4VX/ANW6/wDl5/8A2dH/AAqv/q3X/wAvP/7Oj/hVf/Vuv/l5/wD2dH/Cq/8Aq3X/AMvP/wCzo/4VX/1br/5ef/2dH/Cq/wDq3X/y8/8A7Oj/AIVX/wBW6/8Al5//AGdH/Cq/+rdf/Lz/APs6P+FV/wDVuv8A5ef/ANnR/wAKr/6t1/8ALz/+zo/4VX/1br/5ef8A9nR/wqv/AKt1/wDLz/8As6P+FV/9W6/+Xn/9nR/wqv8A6t1/8vP/AOzo/wCFV/8AVuv/AJef/wBnR/wqv/q3X/y8/wD7Oj/hVf8A1br/AOXn/wDZ0f8ACq/+rdf/AC8//s6P+FV/9W6/+Xn/APZ0f8Kr/wCrdf8Ay8//ALOj/hVf/Vuv/l5//Z0f8Kr/AOrdf/Lz/wDs6P8AhVf/AFbr/wCXn/8AZ0f8Kr/6t1/8vP8A+zo/4VX/ANW6/wDl5/8A2dH/AAqv/q3X/wAvP/7Oj/hVf/Vuv/l5/wD2dH/Cq/8Aq3X/AMvP/wCzo/4VX/1br/5ef/2dH/Cq/wDq3X/y8/8A7Ov/2Q=="
            : "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/wAALCAAwAEABAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1F1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/APK4K0YO1aEFaMHatGCtCDtWjBWjB2rwqCtGDtWhBWjB2rRgrQg7VowVowdq8KgrRg7VoQVowdq0YK0IO1aMFaMHavCoK0YO1aEFaMHatGCtCDtWjBWjB2rwqCtGDtWhBWjB2rRgrQg7VowVowdq8KgrRg7VoQVowdq0YK0IO1aMFaMHav/Z"
        guard let data = Data(base64Encoded: encoded) else { throw CaptureError.imageEncodingFailed }
        return data
#endif
    }

    private func waitForJourneyResult<T>(
        _ operation: (@escaping (Result<T, JourneyError>) -> Void) -> Void
    ) throws -> T {
        let expectation = expectation(description: "journey result")
        var result: Result<T, JourneyError>?
        operation {
            result = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        return try XCTUnwrap(result).get()
    }

    private func waitForResult<T>(
        _ operation: (@escaping (Result<T, Error>) -> Void) -> Void
    ) -> Result<T, Error> {
        let expectation = expectation(description: "capture result")
        var result: Result<T, Error>!
        operation {
            result = $0
            expectation.fulfill()
        }
        wait(for: [expectation], timeout: 5)
        return result
    }

    private func mintLiveToken(apiURL: URL, apiKey: String, reference: String) throws -> String {
        var request = URLRequest(url: apiURL.appendingPathComponent("v1/sessions"))
        request.httpMethod = "POST"
        request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: [
            "level": "lv_local",
            "reference": reference,
        ])
        let expectation = expectation(description: "live session")
        var result: Result<Data, Error>?
        URLSession.shared.dataTask(with: request) { data, response, error in
            if let error {
                result = .failure(error)
            } else if let response = response as? HTTPURLResponse,
                      !(200..<300).contains(response.statusCode) {
                result = .failure(LiveSessionError.http(response.statusCode, data ?? Data()))
            } else {
                result = .success(data ?? Data())
            }
            expectation.fulfill()
        }.resume()
        wait(for: [expectation], timeout: 30)
        let data = try XCTUnwrap(result).get()
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let urlString = try XCTUnwrap(object["url"] as? String)
        let token = try XCTUnwrap(urlString.components(separatedBy: "/s/").last)
        XCTAssertFalse(token.isEmpty)
        return token
    }
}

private enum LiveSessionError: Error {
    case http(Int, Data)
}

private final class FakeJourneyServer {
    var quality = QualityPolicy(blurMin: 180, glareMax: 0.08)
    var sessionStatus = "created"
    var sessionStatuses: [String] = []
    var conflict = false
    var uploads: [String: Data] = [:]
    var lastUploadHeaders: [String: String] = [:]
    var faceCalls: [Int] = []
    var faceResponses: [FaceResult] = []

    func handle(_ request: URLRequest) -> (Int, [String: String], Data) {
        guard let url = request.url else { return (500, [:], Data()) }
        let path = url.path
        if conflict && path == "/j/session" {
            return json(status: 409, object: ["error": ["code": "bad_state", "message": "Already advanced."]])
        }
        if request.httpMethod == "GET", path == "/j/session" {
            let status = sessionStatuses.isEmpty ? sessionStatus : sessionStatuses.removeFirst()
            return json(status: 200, object: [
                "status": status,
                "locale": "en",
                "documents": ["bd_nid_smart"],
                "steps": ["welcome", "capture"],
                "quality": ["blur_min": quality.blurMin, "glare_max": quality.glareMax],
            ])
        }
        if request.httpMethod == "POST", path == "/j/upload-url" {
            let body = (try? JSONSerialization.jsonObject(with: requestBody(request))) as? [String: Any]
            let kind = body?["kind"] as? String ?? "doc-front"
            let frame = (body?["frame"] as? NSNumber)?.intValue ?? 0
            let uploadPath = kind == "selfie" ? "selfie-\(frame).jpg" : "doc-front.jpg"
            return json(status: 200, object: [
                "url": "http://fake.local/gcs/\(uploadPath)",
                "path": "fake-session/\(uploadPath)",
                "headers": ["x-goog-content-length-range": "0,8388608", "X-Test-Signed": "preserve-me"],
            ])
        }
        if request.httpMethod == "PUT", path.hasPrefix("/gcs/") {
            let name = URL(fileURLWithPath: path).deletingPathExtension().lastPathComponent
            uploads[name == "doc-front" ? "doc-front" : name] = request.httpBody ?? request.httpBodyStream.flatMap { stream in
                stream.open()
                defer { stream.close() }
                var data = Data()
                let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: 64 * 1024)
                defer { buffer.deallocate() }
                while stream.hasBytesAvailable {
                    let count = stream.read(buffer, maxLength: 64 * 1024)
                    if count <= 0 { break }
                    data.append(buffer, count: count)
                }
                return data
            } ?? Data()
            lastUploadHeaders = request.allHTTPHeaderFields ?? [:]
            return (200, [:], Data())
        }
        if request.httpMethod == "POST", path == "/j/face" {
            let body = (try? JSONSerialization.jsonObject(with: requestBody(request))) as? [String: Any]
            faceCalls.append((body?["frame_count"] as? NSNumber)?.intValue ?? 0)
            let response = faceResponses.isEmpty
                ? .done(status: "approved", redirectURL: nil)
                : faceResponses.removeFirst()
            switch response {
            case .done(let status, let redirectURL):
                return json(status: 200, object: ["status": status, "redirect_url": redirectURL?.absoluteString ?? ""])
            case .challenge(let prompt, let reason, let observed, let expected):
                var object: [String: Any] = ["status": "challenge", "prompt": prompt]
                if let reason { object["reason"] = reason }
                if let observed { object["observed"] = observed }
                if let expected { object["expected"] = expected }
                return json(status: 200, object: object)
            }
        }
        if request.httpMethod == "POST", path == "/j/confirm" {
            return json(status: 200, object: ["status": "face_pending"])
        }
        if request.httpMethod == "POST", path == "/j/extract" {
            return json(status: 200, object: ["status": "face_pending"])
        }
        if request.httpMethod == "POST" {
            return json(status: 200, object: ["status": "created"])
        }
        return json(status: 404, object: ["error": ["code": "unavailable", "message": "Not found."]])
    }

    private func json(status: Int, object: [String: Any]) -> (Int, [String: String], Data) {
        let data = (try? JSONSerialization.data(withJSONObject: object)) ?? Data()
        return (status, ["Content-Type": "application/json"], data)
    }

    private func requestBody(_ request: URLRequest) -> Data {
        if let body = request.httpBody { return body }
        guard let stream = request.httpBodyStream else { return Data() }
        stream.open()
        defer { stream.close() }
        var body = Data()
        let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: 4096)
        defer { buffer.deallocate() }
        while stream.hasBytesAvailable {
            let count = stream.read(buffer, maxLength: 4096)
            if count <= 0 { break }
            body.append(buffer, count: count)
        }
        return body
    }
}

private final class FakeJourneyURLProtocol: URLProtocol {
    static var server: FakeJourneyServer?

    override class func canInit(with request: URLRequest) -> Bool {
        request.url?.host == "fake.local"
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let server = FakeJourneyURLProtocol.server, let url = request.url else { return }
        let outcome = server.handle(request)
        let response = HTTPURLResponse(url: url, statusCode: outcome.0,
                                       httpVersion: "HTTP/1.1", headerFields: outcome.1)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        if !outcome.2.isEmpty { client?.urlProtocol(self, didLoad: outcome.2) }
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
