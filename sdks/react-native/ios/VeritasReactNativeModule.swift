import Foundation
import React
import VeritasSDK

/**
 * React Native adapter for the iOS native SDK.
 *
 * Camera UI stays in DocumentCapture/LivenessCapture. The host's native
 * coordinator calls emitStep/emitCompleted/emitError as screens advance; this
 * adapter only translates those native states into the shared event contract.
 */
@objc(VeritasNative)
final class VeritasReactNativeModule: RCTEventEmitter {
    private var client: JourneyClient?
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
        journey.bootstrap { [weak self] result in
            DispatchQueue.main.async {
                guard let self, !self.stopped else { return }
                switch result {
                case .success(let bootstrap):
                    self.emit("ready", ["status": bootstrap.status])
                    if let step = bootstrap.steps.first { self.emitStep(step) }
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
        resolve(nil)
    }

    /** Called by the native capture coordinator, never with applicant data. */
    func emitStep(_ name: String) { emit("step", ["name": name]) }

    /** Called only after the native journey reaches its terminal decision. */
    func emitCompleted(_ status: String) { emit("completed", ["status": status]) }

    /** Normalizes transport/camera failures to the Web SDK error contract. */
    func emitError(_ code: String) { emit("error", ["code": code]) }

    private func emit(_ type: String, _ payload: [String: String]) {
        guard !stopped else { return }
        var body: [String: String] = ["type": type]
        payload.forEach { body[$0.key] = $0.value }
        sendEvent(withName: "VeritasEvent", body: body)
    }
}
