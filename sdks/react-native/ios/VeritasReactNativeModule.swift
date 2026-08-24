import Foundation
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

    override static func requiresMainQueueSetup() -> Bool { false }

    override func supportedEvents() -> [String]! { ["VeritasEvent"] }

    @objc(start:resolver:rejecter:)
    func start(
        options: NSDictionary,
        resolver resolve: @escaping RCTPromiseResolveBlock,
        rejecter reject: @escaping RCTPromiseRejectBlock
    ) {
        guard let token = options["token"] as? String, !token.isEmpty,
              let baseURLString = options["baseURL"] as? String,
              let baseURL = URL(string: baseURLString) else {
            emitError("unavailable")
            resolve(nil)
            return
        }

        stopped = false
        let journey = VeritasSDK(token: token).journeyClient(baseURL: baseURL)
        client = journey
        let queue = OfflineUploadQueue(client: journey)
        offlineQueue = queue
        if #available(iOS 13.0, *) {
            _ = queue.registerBackgroundTask()
        }
        journey.bootstrap { [weak self] result in
            DispatchQueue.main.async {
                guard let self, !self.stopped else { return }
                switch result {
                case .success(let bootstrap):
                    self.emit("ready", ["status": bootstrap.status])
                    if let step = bootstrap.steps.first { self.emitStep(step) }
                    self.resumeOffline(queue)
                    if (options["autoCapture"] as? Bool) == true {
                        guard let presenter = self.presenterViewController() else {
                            self.emitError("unavailable")
                            resolve(nil)
                            return
                        }
                        presenter.present(
                            VeritasCaptureViewController(client: journey, bootstrap: bootstrap, module: self),
                            animated: true
                        )
                    }
                    resolve(nil)
                case .failure:
                    self.emitError("unavailable")
                    resolve(nil)
                }
            }
        }
    }

    @objc(stop:rejecter:)
    func stop(resolve: @escaping RCTPromiseResolveBlock, rejecter reject: RCTPromiseRejectBlock) {
        stopped = true
        client = nil
        offlineQueue = nil
        resolve(nil)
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
    private func resumeOffline(_ queue: OfflineUploadQueue) {
        queue.drain { [weak self] _ in
            guard let self else { return }
            DispatchQueue.main.async {
                queue.consumeEvents().forEach { event in
                    switch event {
                    case .expiredSession: self.emitCompleted("expired")
                    case .terminalDecision(_, let status): self.emitCompleted(status)
                    }
                }
                queue.decisionContinuations
                    .filter { $0.stage != .document }
                    .distinct(by: { ($0.baseURL, $0.token, $0.stage, $0.frameCount) })
                    .forEach { continuation in
                        queue.resume(continuation) { result in
                            DispatchQueue.main.async {
                                switch result {
                                case .completed(_):
                                    queue.consumeEvents().forEach { event in
                                        if case .terminalDecision(_, let status) = event { self.emitCompleted(status) }
                                    }
                                case .needsHostOperation(let next):
                                    self.emitStep(next.stage == .face ? "selfie" : next.stage.rawValue)
                                case .pending: break
                                case .failed: self.emitError("unavailable")
                                }
                            }
                        }
                    }
            }
        }
    }
}

private extension Array {
    func distinct<Key: Hashable>(by key: (Element) -> Key) -> [Element] {
        var seen = Set<AnyHashable>()
        return filter { seen.insert(AnyHashable(key($0))).inserted }
    }
}
