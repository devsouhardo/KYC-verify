import Foundation
import Network
import React
import VeritasSDK
import UIKit

/**
 * React Native adapter for the iOS native SDK.
 *
 * Camera UI stays in DocumentCapture/LivenessCapture. The bundled example
 * coordinator is opt-in through `autoCapture`; existing hosts can continue to
 * provide their own coordinator while receiving the same event contract.
 */
@objc(VeritasNative)
final class VeritasReactNativeModule: RCTEventEmitter {
    private var client: JourneyClient?
    private var offlineQueue: OfflineUploadQueue?
    private var stopped = false
    private let connectivityQueue = DispatchQueue(label: "com.veritas.reactnative.connectivity")
    private var pathMonitor: NWPathMonitor?
    private var pendingRetry: DispatchWorkItem?
    private let generationLock = NSLock()
    private var startGeneration = 0
    private var retryDelay = initialRetryDelay
    private var attemptInFlight = false
    private var captureClaimed = false

    override static func requiresMainQueueSetup() -> Bool { false }

    override func supportedEvents() -> [String]! { ["VeritasEvent"] }

    @objc(start:resolver:rejecter:)
    func start(
        options: NSDictionary,
        resolver resolve: @escaping RCTPromiseResolveBlock,
        rejecter reject: @escaping RCTPromiseRejectBlock
    ) {
        let generation = advanceGeneration()
        guard let token = options["token"] as? String, !token.isEmpty,
              let baseURLString = options["baseURL"] as? String,
              let baseURL = URL(string: baseURLString) else {
            DispatchQueue.main.async { [weak self] in
                guard let self, self.isActive(generation) else { resolve(nil); return }
                self.cancelAllRetries()
                self.attemptInFlight = false
                self.captureClaimed = false
                self.client = nil
                self.offlineQueue = nil
                self.stopped = false
                self.emitError("unavailable")
                resolve(nil)
            }
            return
        }

        let autoCapture = (options["autoCapture"] as? Bool) == true
        var didResolve = false
        let resolveOnce = {
            dispatchPrecondition(condition: .onQueue(.main))
            guard !didResolve else { return }
            didResolve = true
            resolve(nil)
        }
        DispatchQueue.main.async { [weak self] in
            guard let self else { resolveOnce(); return }
            guard self.isActive(generation) else { resolveOnce(); return }
            self.cancelAllRetries()
            self.attemptInFlight = false
            self.captureClaimed = false
            self.retryDelay = Self.initialRetryDelay
            self.stopped = false
            let journey = VeritasSDK(token: token).journeyClient(baseURL: baseURL)
            self.client = journey
            let queue = OfflineUploadQueue(client: journey)
            self.offlineQueue = queue
            self.attemptStart(
                queue,
                journey: journey,
                autoCapture: autoCapture,
                generation: generation,
                resolveOnce: resolveOnce
            )
        }
    }

    private func attemptStart(
        _ queue: OfflineUploadQueue,
        journey: JourneyClient,
        autoCapture: Bool,
        generation: Int,
        resolveOnce: @escaping () -> Void
    ) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard isActive(generation), !stopped, !attemptInFlight else { return }
        attemptInFlight = true
        journey.bootstrap { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.isActive(generation), !self.stopped else { return }
                switch result {
                case .success(let bootstrap):
                    self.emit("ready", ["status": bootstrap.status])
                    if let step = bootstrap.steps.first { self.emitStep(step) }
                    self.resumeOffline(
                        queue,
                        journey: journey,
                        bootstrap: bootstrap,
                        autoCapture: autoCapture,
                        generation: generation
                    ) { outcome in
                        guard self.isActive(generation), !self.stopped else { return }
                        self.attemptInFlight = false
                        if outcome.retryNeeded {
                            self.scheduleBackoffRetry(
                                queue,
                                journey: journey,
                                autoCapture: autoCapture,
                                generation: generation,
                                resolveOnce: resolveOnce
                            )
                        } else if autoCapture && !outcome.claimed {
                            self.resetRetryState()
                            self.presentCapture(journey: journey, bootstrap: bootstrap)
                        } else {
                            self.resetRetryState()
                        }
                        resolveOnce()
                    }
                case .failure:
                    self.attemptInFlight = false
                    self.emitError("unavailable")
                    self.registerConnectivityRetry(
                        queue,
                        journey: journey,
                        autoCapture: autoCapture,
                        generation: generation,
                        resolveOnce: resolveOnce
                    )
                    resolveOnce()
                }
            }
        }
    }

    @objc(stop:rejecter:)
    func stop(resolve: @escaping RCTPromiseResolveBlock, rejecter reject: RCTPromiseRejectBlock) {
        let generation = advanceGeneration()
        DispatchQueue.main.async { [weak self] in
            guard let self else { resolve(nil); return }
            guard self.isActive(generation) else { resolve(nil); return }
            self.attemptInFlight = false
            self.captureClaimed = false
            self.stopped = true
            self.cancelAllRetries()
            self.retryDelay = Self.initialRetryDelay
            self.client = nil
            self.offlineQueue = nil
            resolve(nil)
        }
    }

    override func invalidate() {
        let generation = advanceGeneration()
        let cleanup = { [weak self] in
            guard let self else { return }
            guard self.isActive(generation) else { return }
            self.attemptInFlight = false
            self.captureClaimed = false
            self.stopped = true
            self.cancelAllRetries()
            self.retryDelay = Self.initialRetryDelay
            self.client = nil
            self.offlineQueue = nil
        }
        if Thread.isMainThread { cleanup() } else { DispatchQueue.main.sync(execute: cleanup) }
        super.invalidate()
    }

    /** Called by the native capture coordinator, never with applicant data. */
    func emitStep(_ name: String) { emit("step", ["name": name]) }

    /** Called only after the native journey reaches its terminal decision. */
    func emitCompleted(_ status: String) { emit("completed", ["status": status]) }

    /** Normalizes transport/camera failures to the Web SDK error contract. */
    func emitError(_ code: String) { emit("error", ["code": code]) }

    private func presenterViewController() -> UIViewController? {
        if let presented = RCTPresentedViewController() { return presented }
        let windows = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows)
            .sorted { $0.isKeyWindow && !$1.isKeyWindow }
        let roots = windows
            .compactMap(\.rootViewController)
        return roots.first.map { topViewController($0) }
    }

    private func presentCapture(
        journey: JourneyClient,
        bootstrap: Bootstrap,
        continuation: OfflineDecisionContinuation? = nil,
        faceChallenge: FaceChallenge? = nil
    ) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard !captureClaimed else { return }
        captureClaimed = true
        guard let presenter = presenterViewController() else {
            emitError("unavailable")
            return
        }
        presenter.present(
            VeritasCaptureViewController(
                client: journey,
                bootstrap: bootstrap,
                module: self,
                continuation: continuation,
                faceChallenge: faceChallenge
            ),
            animated: true
        )
    }

    private func topViewController(_ controller: UIViewController) -> UIViewController {
        if let presented = controller.presentedViewController {
            return topViewController(presented)
        }
        if let navigation = controller as? UINavigationController, let visible = navigation.visibleViewController {
            return topViewController(visible)
        }
        if let tab = controller as? UITabBarController, let selected = tab.selectedViewController {
            return topViewController(selected)
        }
        return controller
    }

    private func emit(_ type: String, _ payload: [String: String]) {
        guard !stopped else { return }
        var body: [String: String] = ["type": type]
        payload.forEach { body[$0.key] = $0.value }
        sendEvent(withName: "VeritasEvent", body: body)
    }

    /** Foreground handoff for jobs delivered by BGTaskScheduler after relaunch. */
    private func resumeOffline(
        _ queue: OfflineUploadQueue,
        journey: JourneyClient,
        bootstrap: Bootstrap,
        autoCapture: Bool,
        generation: Int,
        completion: @escaping (ResumeOutcome) -> Void
    ) {
        queue.drain { [weak self] drainResult in
            guard let self else { return }
            DispatchQueue.main.async {
                guard self.isActive(generation), !self.stopped else { return }
                queue.consumeEvents().forEach { event in
                    switch event {
                    case .expiredSession: self.emitCompleted("expired")
                    case .terminalDecision(_, let status): self.emitCompleted(status)
                    }
                }
                guard let continuation = self.selectContinuation(queue.decisionContinuations, journey: journey) else {
                    completion(ResumeOutcome(claimed: false))
                    return
                }
                guard (try? drainResult.get()) != nil, !queue.hasPendingUploads(for: continuation) else {
                    // A durable journey already owns this token. Do not open a
                    // second consent flow while its evidence awaits delivery.
                    completion(ResumeOutcome(claimed: true, retryNeeded: true))
                    return
                }
                queue.resume(continuation) { result in
                    DispatchQueue.main.async {
                        guard self.isActive(generation), !self.stopped else { return }
                        var retryNeeded = false
                        switch result {
                        case .completed(_):
                            queue.consumeEvents().forEach { event in
                                if case .terminalDecision(_, let status) = event { self.emitCompleted(status) }
                            }
                        case .needsHostOperation(let next, let faceChallenge):
                            self.emitStep(next.stage == .face ? "selfie" : next.stage.rawValue)
                            if autoCapture {
                                self.presentCapture(
                                    journey: journey,
                                    bootstrap: bootstrap,
                                    continuation: next,
                                    faceChallenge: faceChallenge
                                )
                            }
                        case .pending: break
                        case .failed:
                            self.emitError("unavailable")
                            retryNeeded = true
                        }
                        completion(ResumeOutcome(claimed: true, retryNeeded: retryNeeded))
                    }
                }
            }
        }
    }

    private func registerConnectivityRetry(
        _ queue: OfflineUploadQueue,
        journey: JourneyClient,
        autoCapture: Bool,
        generation: Int,
        resolveOnce: @escaping () -> Void
    ) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard isActive(generation), !stopped, pathMonitor == nil,
              pendingRetry == nil, !captureClaimed else { return }
        let monitor = NWPathMonitor()
        pathMonitor = monitor
        monitor.pathUpdateHandler = { [weak self, weak monitor] path in
            guard path.status == .satisfied else { return }
            DispatchQueue.main.async {
                guard let self, let monitor, self.pathMonitor === monitor,
                      self.isActive(generation), !self.stopped else { return }
                self.cancelConnectivityRetry()
                self.scheduleBackoffRetry(
                    queue,
                    journey: journey,
                    autoCapture: autoCapture,
                    generation: generation,
                    resolveOnce: resolveOnce
                )
            }
        }
        monitor.start(queue: connectivityQueue)
    }

    private func cancelConnectivityRetry() {
        dispatchPrecondition(condition: .onQueue(.main))
        pathMonitor?.cancel()
        pathMonitor = nil
    }

    private func scheduleBackoffRetry(
        _ queue: OfflineUploadQueue,
        journey: JourneyClient,
        autoCapture: Bool,
        generation: Int,
        resolveOnce: @escaping () -> Void
    ) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard isActive(generation), !stopped, pendingRetry == nil, !captureClaimed else { return }
        let retry = DispatchWorkItem { [weak self] in
            guard let self, self.pendingRetry?.isCancelled == false else { return }
            self.pendingRetry = nil
            guard self.isActive(generation), !self.stopped else { return }
            self.attemptStart(
                queue,
                journey: journey,
                autoCapture: autoCapture,
                generation: generation,
                resolveOnce: resolveOnce
            )
        }
        pendingRetry = retry
        DispatchQueue.main.asyncAfter(deadline: .now() + retryDelay, execute: retry)
        retryDelay = min(retryDelay * 2, Self.maximumRetryDelay)
    }

    private func resetRetryState() {
        dispatchPrecondition(condition: .onQueue(.main))
        cancelAllRetries()
        retryDelay = Self.initialRetryDelay
    }

    private func cancelAllRetries() {
        dispatchPrecondition(condition: .onQueue(.main))
        pendingRetry?.cancel()
        pendingRetry = nil
        cancelConnectivityRetry()
    }

    private func advanceGeneration() -> Int {
        generationLock.lock()
        defer { generationLock.unlock() }
        startGeneration += 1
        return startGeneration
    }

    private func isActive(_ generation: Int) -> Bool {
        generationLock.lock()
        defer { generationLock.unlock() }
        return generation == startGeneration
    }

    private func selectContinuation(
        _ continuations: [OfflineDecisionContinuation],
        journey: JourneyClient
    ) -> OfflineDecisionContinuation? {
        continuations
            .filter {
                $0.token == journey.token &&
                    normalized($0.baseURL) == normalized(journey.baseURL)
            }
            .max {
                let left = (stagePriority($0.stage), $0.frameCount ?? $0.frame)
                let right = (stagePriority($1.stage), $1.frameCount ?? $1.frame)
                return left < right
            }
    }

    private func normalized(_ url: URL) -> String {
        url.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    }

    private func stagePriority(_ stage: OfflineContinuationStage) -> Int {
        switch stage {
        case .document: return 1
        case .extract: return 2
        case .confirm: return 3
        case .face: return 4
        case .decision: return 5
        }
    }

    private struct ResumeOutcome {
        let claimed: Bool
        var retryNeeded = false
    }

    private static let initialRetryDelay: TimeInterval = 1
    private static let maximumRetryDelay: TimeInterval = 30
}
