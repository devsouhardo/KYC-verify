import Foundation
import UIKit
import AVFoundation
import VeritasSDK

/// Small native coordinator used by the repository example. The camera,
/// quality gate, signed uploads, and active-liveness loop all remain in the
/// iOS SDK; this view controller only sequences them and emits Web-shaped
/// lifecycle milestones through the existing bridge module.
final class VeritasCaptureViewController: UIViewController {
    private let client: JourneyClient
    private let bootstrap: Bootstrap
    private weak var module: VeritasReactNativeModule?
    private let offlineQueue: OfflineUploadQueue
    private var document: DocumentCapture?
    private var liveness: LivenessCapture?
    private var documentPreview: AVCaptureVideoPreviewLayer?
    private var livenessPreview: AVCaptureVideoPreviewLayer?
    private var edgeGuide: EdgeGuideOverlay?
    private var faceGuide: FaceGuideOverlay?
    private var titleLabel = UILabel()
    private var detailLabel = UILabel()
    private var action = UIButton(type: .system)
    private var sideIndex = 0
    private var docType = "bd_nid_smart"
    private var sides = ["doc-front"]
    private var finished = false
    private let resumeSeed: ResumeSeed?
    private var replayContinuation: OfflineDecisionContinuation?

    struct ResumeSeed {
        let stage: OfflineContinuationStage
        let kind: String?
        let frame: Int
        let frameCount: Int
        let docType: String?
        let faceChallenge: FaceChallenge?

        init(_ continuation: OfflineDecisionContinuation, faceChallenge: FaceChallenge? = nil) {
            stage = continuation.stage
            kind = continuation.kind
            frame = continuation.frame
            frameCount = continuation.frameCount ?? continuation.frame
            docType = continuation.docType
            self.faceChallenge = faceChallenge
        }
    }

    /// What the single action button does next. Kept explicit so the button's
    /// behavior never has to be inferred from the copy on screen.
    private enum Stage { case consent, document, documentFixture, liveness, livenessFixture, done, failed }

    private var stage: Stage = .consent

    init(
        client: JourneyClient,
        bootstrap: Bootstrap,
        module: VeritasReactNativeModule,
        continuation: OfflineDecisionContinuation? = nil,
        faceChallenge: FaceChallenge? = nil
    ) {
        self.client = client
        self.bootstrap = bootstrap
        self.module = module
        self.offlineQueue = OfflineUploadQueue(client: client)
        self.resumeSeed = continuation.map { ResumeSeed($0, faceChallenge: faceChallenge) }
        self.replayContinuation = continuation
        super.init(nibName: nil, bundle: nil)
        docType = resumeSeed?.docType ?? bootstrap.documents.first ?? "bd_nid_smart"
        sides = docType == "passport" ? ["doc-front"] : ["doc-front", "doc-back"]
        if resumeSeed?.stage == .document, let captured = resumeSeed?.kind,
           let capturedIndex = sides.firstIndex(of: captured) {
            sideIndex = capturedIndex + 1
        }
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 16 / 255, green: 21 / 255, blue: 16 / 255, alpha: 1)
        buildControls()
        AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
            DispatchQueue.main.async {
                guard let self else { return }
                if granted { self.beginAtPersistedStage() }
                else { self.showError("Camera permission is required for the native capture flow.") }
            }
        }
    }

    private func beginAtPersistedStage() {
        switch resumeSeed?.stage {
        case .document: sideIndex < sides.count ? showDocument() : extractAndConfirm()
        case .confirm: confirmAndShowLiveness()
        case .face: showLiveness()
        case .extract: extractAndConfirm()
        case .decision: showError("The verification decision is still pending.")
        case nil: beginConsent()
        }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        documentPreview?.frame = view.bounds
        livenessPreview?.frame = view.bounds
        edgeGuide?.frame = view.bounds
        faceGuide?.frame = view.bounds
    }

    private func buildControls() {
        titleLabel.textColor = UIColor(red: 231 / 255, green: 244 / 255, blue: 223 / 255, alpha: 1)
        titleLabel.font = .systemFont(ofSize: 24, weight: .semibold)
        detailLabel.textColor = UIColor(red: 169 / 255, green: 187 / 255, blue: 158 / 255, alpha: 1)
        detailLabel.numberOfLines = 0
        action.setTitleColor(.white, for: .normal)
        action.backgroundColor = UIColor(red: 44 / 255, green: 110 / 255, blue: 65 / 255, alpha: 1)
        action.layer.cornerRadius = 8
        action.addTarget(self, action: #selector(actionTapped), for: .touchUpInside)
        let panel = UIStackView(arrangedSubviews: [titleLabel, detailLabel, action])
        panel.axis = .vertical
        panel.spacing = 12
        panel.translatesAutoresizingMaskIntoConstraints = false
        panel.isLayoutMarginsRelativeArrangement = true
        panel.layoutMargins = UIEdgeInsets(top: 18, left: 24, bottom: 26, right: 24)
        panel.backgroundColor = UIColor.black.withAlphaComponent(0.78)
        view.addSubview(panel)
        NSLayoutConstraint.activate([
            panel.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            panel.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            panel.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor),
            action.heightAnchor.constraint(equalToConstant: 48),
        ])
    }

    private func beginConsent() {
        stage = .consent
        titleLabel.text = "Consent"
        detailLabel.text = "Your consent starts the sandbox verification."
        action.setTitle("Continue", for: .normal)
        action.isEnabled = true
    }

    @objc private func actionTapped() {
        guard action.isEnabled else { return }
        switch stage {
        case .consent: giveConsent()
        case .document: captureDocument()
        case .documentFixture: uploadDocumentFixture(sides[sideIndex])
        case .liveness: startLiveness()
        case .livenessFixture: uploadFixtureLiveness()
        case .done: dismiss(animated: true)
        case .failed: module?.emitError("unavailable"); dismiss(animated: true)
        }
    }

    private func giveConsent() {
        action.isEnabled = false
        module?.emitStep("consent")
        client.consent { [weak self] result in
            DispatchQueue.main.async {
                switch result {
                case .success: self?.showDocument()
                case .failure(let error): self?.showError(error.localizedDescription)
                }
            }
        }
    }

    private func showDocument() {
        clearCaptureViews()
        stage = .document
        titleLabel.text = sideIndex == 0 ? "Capture document front" : "Capture document back"
        detailLabel.text = "Place the \(docType) inside the guide, then capture the \(sides[sideIndex]) side."
        action.setTitle("Capture \(sideIndex == 0 ? "front" : "back")", for: .normal)
        action.isHidden = false
        action.isEnabled = true
        // Step names stay in the Web SDK's route vocabulary (see the package
        // README): a host's analytics keyed on "capture"/"selfie" keeps working
        // when the same customer moves from the web journey to this bridge.
        module?.emitStep("capture")
        do {
            let capture = DocumentCapture(client: client, policy: bootstrap.quality)
            capture.onQuality = { [weak self] quality in
                if quality.ok { self?.detailLabel.text = "Document framed and ready." }
                self?.edgeGuide?.quality = quality
            }
            try capture.configure()
            document = capture
            documentPreview = capture.makePreviewLayer()
            if let layer = documentPreview { view.layer.insertSublayer(layer, at: 0) }
            let guide = EdgeGuideOverlay(frame: view.bounds)
            edgeGuide = guide
            view.addSubview(guide)
            try capture.start()
        } catch {
            stage = .documentFixture
            action.setTitle("Use sandbox fixture", for: .normal)
            detailLabel.text = "Camera unavailable (common in Simulator). Use the local sandbox fixture to continue."
        }
    }

    private func captureDocument() {
        guard let capture = document else {
            uploadDocumentFixture(sides[sideIndex])
            return
        }
        action.isEnabled = false
        let kind = sides[sideIndex]
        capture.captureAndUpload(
            kind: kind,
            docType: docType,
            continuationStage: sideIndex + 1 < sides.count ? .document : .extract
        ) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                switch result {
                case .success(let quality) where quality.ok:
                    if self.offlineQueue.pendingCount > 0 {
                        self.showQueued()
                    } else {
                        self.advanceAfterDocument(kind)
                        self.sideIndex += 1
                        if self.sideIndex < self.sides.count { self.showDocument() } else { self.extractAndConfirm() }
                    }
                case .success:
                    self.detailLabel.text = "Move closer and reduce glare, then try again."
                    self.action.isEnabled = true
                case .failure(let error):
                    if self.offlineQueue.pendingCount > 0 { self.showQueued() }
                    else {
                        self.stage = .documentFixture
                        self.detailLabel.text = "Capture failed: \(error.localizedDescription). Use the sandbox fixture if this Simulator has no camera."
                        self.action.setTitle("Use sandbox fixture", for: .normal)
                        self.action.isEnabled = true
                    }
                }
            }
        }
    }

    private func showQueued() {
        titleLabel.text = "Upload queued"
        detailLabel.text = "Your capture is safely stored and will resume when the network returns."
        action.isHidden = false
        action.setTitle("Close", for: .normal)
        action.isEnabled = true
        action.removeTarget(nil, action: nil, for: .allEvents)
        action.addTarget(self, action: #selector(closeQueued), for: .touchUpInside)
    }

    @objc private func closeQueued() { dismiss(animated: true) }

    private func uploadDocumentFixture(_ kind: String) {
        action.isEnabled = false
        client.putOrQueue(
            kind: kind,
            docType: docType,
            jpeg: fixtureData(label: kind),
            queue: offlineQueue,
            stage: sideIndex + 1 < sides.count ? .document : .extract
        ) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                switch result {
                case .success(.queued): self.showQueued()
                case .success(.uploaded):
                    self.advanceAfterDocument(kind)
                    self.sideIndex += 1
                    if self.sideIndex < self.sides.count { self.showDocument() } else { self.extractAndConfirm() }
                case .failure(let error): self.showError(error.localizedDescription)
                }
            }
        }
    }

    private func extractAndConfirm() {
        clearCaptureViews()
        titleLabel.text = "Reading your document"
        detailLabel.text = "Upload complete. Extracting fields, then confirming them."
        action.isHidden = true
        module?.emitStep("extracting")
        client.extract { [weak self] result in
            switch result {
            case .failure(let error): DispatchQueue.main.async { self?.showError(error.localizedDescription) }
            case .success(let response):
                guard let self else { return }
                if response["status"] as? String == "face_pending" {
                    self.module?.emitStep("confirm")
                    self.client.confirm { confirmResult in
                        DispatchQueue.main.async {
                            switch confirmResult {
                            case .success:
                                self.advanceReplay(to: .face)
                                self.showLiveness()
                            case .failure(let error): self.showError(error.localizedDescription)
                            }
                        }
                    }
                } else {
                    DispatchQueue.main.async { self.complete(response["status"] as? String ?? "review") }
                }
            }
        }
    }

    private func confirmAndShowLiveness() {
        clearCaptureViews()
        titleLabel.text = "Confirming your document"
        detailLabel.text = "Your uploaded document is ready. Continuing to selfie liveness."
        action.isHidden = true
        module?.emitStep("confirm")
        client.confirm { [weak self] result in
            DispatchQueue.main.async {
                switch result {
                case .success:
                    self?.advanceReplay(to: .face)
                    self?.showLiveness()
                case .failure(let error): self?.showError(error.localizedDescription)
                }
            }
        }
    }

    private func showLiveness() {
        clearCaptureViews()
        stage = .liveness
        titleLabel.text = "Selfie liveness"
        detailLabel.text = resumeSeed?.faceChallenge.map {
            promptMessage($0.prompt) + (challengeGuidance($0).map { "\n\($0)" } ?? "")
        } ?? "Keep your face in the oval and follow the turn prompt."
        action.isHidden = false
        action.setTitle(resumeSeed?.faceChallenge == nil ? "Start selfie" : "Continue selfie challenge", for: .normal)
        action.isEnabled = true
        module?.emitStep("selfie")
        do {
            let capture = LivenessCapture(client: client)
            try capture.configure()
            liveness = capture
            livenessPreview = capture.makePreviewLayer()
            if let layer = livenessPreview { view.layer.insertSublayer(layer, at: 0) }
            let guide = FaceGuideOverlay(frame: view.bounds)
            faceGuide = guide
            view.addSubview(guide)
        } catch {
            stage = .livenessFixture
            detailLabel.text = "Camera unavailable (common in Simulator). Use the local sandbox selfie fixture."
            action.setTitle("Use sandbox selfie fixture", for: .normal)
        }
    }

    private func startLiveness() {
        guard let capture = liveness else { uploadFixtureLiveness(); return }
        action.isEnabled = false
        capture.start(
            initialFrameCount: resumeSeed?.frameCount ?? 0,
            initialChallenge: resumeSeed?.faceChallenge,
            onPhase: { [weak self] phase, challenge in
            self?.faceGuide?.show(phase: phase, challenge: challenge)
            self?.detailLabel.text = challenge.map { promptMessage($0.prompt) + (challengeGuidance($0).map { "\n\($0)" } ?? "") } ?? {
                switch phase { case .holdStill: return "Hold still…"; case .checking: return "Checking…"; case .turn: return "Follow the prompt…" }
            }()
        }, onResult: { [weak self] result in
            switch result {
            case .success(let decision):
                if self?.offlineQueue.pendingCount ?? 0 > 0 { self?.showQueued() }
                else { self?.complete(decision.status) }
            case .failure(let error):
                DispatchQueue.main.async {
                    if self?.offlineQueue.pendingCount ?? 0 > 0 { self?.showQueued() }
                    else {
                        self?.stage = .livenessFixture
                        self?.detailLabel.text = "\(error.localizedDescription)\nUse the local sandbox selfie fixture."
                        self?.action.setTitle("Use sandbox selfie fixture", for: .normal)
                        self?.action.isEnabled = true
                    }
                }
            }
        })
    }

    private func uploadFixtureLiveness() {
        action.isEnabled = false
        if let seed = resumeSeed, seed.frameCount > 0, seed.faceChallenge != nil {
            uploadFixtureChallenge(sent: seed.frameCount, remaining: LivenessCapture.challengeFrames)
            return
        }
        uploadFixtureFrames(count: LivenessCapture.holdFrames, base: 0, sent: 0)
    }

    private func uploadFixtureFrames(count: Int, base: Int, sent: Int) {
        if count == 0 { submitFixtureFace(sent: sent) ; return }
        let frame = base + (LivenessCapture.holdFrames - count)
        client.putOrQueue(
            kind: "selfie",
            frame: frame,
            jpeg: fixtureData(label: "selfie-\(frame)"),
            queue: offlineQueue,
            stage: .face,
            frameCount: base + count
        ) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                switch result {
                case .success(.queued): self.showQueued()
                case .success(.uploaded): self.uploadFixtureFrames(count: count - 1, base: base, sent: sent + 1)
                case .failure(let error): self.showError(error.localizedDescription)
                }
            }
        }
    }

    private func submitFixtureFace(sent: Int) {
        client.face(frameCount: sent) { [weak self] result in
            switch result {
            case .failure(let error): DispatchQueue.main.async { self?.showError(error.localizedDescription) }
            case .success(.done(let status, _)): DispatchQueue.main.async { self?.complete(status) }
            case .success(.challenge):
                self?.uploadFixtureChallenge(sent: sent, remaining: LivenessCapture.challengeFrames)
            }
        }
    }

    private func uploadFixtureChallenge(sent: Int, remaining: Int) {
        if remaining == 0 { submitFixtureFace(sent: sent + LivenessCapture.challengeFrames); return }
        let frame = sent + (LivenessCapture.challengeFrames - remaining)
        client.putOrQueue(
            kind: "selfie",
            frame: frame,
            jpeg: fixtureData(label: "selfie-\(frame)"),
            queue: offlineQueue,
            stage: .face,
            frameCount: sent + LivenessCapture.challengeFrames
        ) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                switch result {
                case .success(.queued): self.showQueued()
                case .success(.uploaded): self.uploadFixtureChallenge(sent: sent, remaining: remaining - 1)
                case .failure(let error): self.showError(error.localizedDescription)
                }
            }
        }
    }

    private func complete(_ status: String) {
        guard !finished else { return }
        finished = true
        stage = .done
        titleLabel.text = status == "approved" ? "Verified" : "Verification complete"
        detailLabel.text = "Sandbox decision: \(status)"
        action.isHidden = false
        action.setTitle("Done", for: .normal)
        action.isEnabled = true
        module?.emitStep("result")
        if let continuation = replayContinuation {
            offlineQueue.finishHostOperation(continuation, status: status)
            _ = offlineQueue.consumeEvents()
            replayContinuation = nil
        }
        module?.emitCompleted(status)
    }

    private func advanceAfterDocument(_ kind: String) {
        let nextIndex = sideIndex + 1
        advanceReplay(to: nextIndex < sides.count ? .document : .extract, kind: kind)
    }

    private func advanceReplay(to stage: OfflineContinuationStage, kind: String? = nil) {
        guard let continuation = replayContinuation else { return }
        replayContinuation = offlineQueue.advanceHostOperation(continuation, to: stage, kind: kind)
    }

    private func showError(_ message: String) {
        stage = .failed
        titleLabel.text = "Verification unavailable"
        detailLabel.text = message
        action.isHidden = false
        action.setTitle("Close", for: .normal)
        action.isEnabled = true
    }

    private func clearCaptureViews() {
        document?.release(); document = nil
        liveness?.release(); liveness = nil
        documentPreview?.removeFromSuperlayer(); documentPreview = nil
        livenessPreview?.removeFromSuperlayer(); livenessPreview = nil
        edgeGuide?.removeFromSuperview(); edgeGuide = nil
        faceGuide?.removeFromSuperview(); faceGuide = nil
    }

    private func fixtureData(label: String) -> Data {
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: 900, height: 600))
        return renderer.jpegData(withCompressionQuality: 0.92) { context in
            UIColor(red: 232 / 255, green: 244 / 255, blue: 242 / 255, alpha: 1).setFill()
            context.fill(CGRect(x: 0, y: 0, width: 900, height: 600))
            let attrs: [NSAttributedString.Key: Any] = [.foregroundColor: UIColor(red: 10 / 255, green: 106 / 255, blue: 94 / 255, alpha: 1), .font: UIFont.systemFont(ofSize: 42, weight: .semibold)]
            ("VERITAS SANDBOX" as NSString).draw(at: CGPoint(x: 80, y: 160), withAttributes: attrs)
            (label as NSString).draw(at: CGPoint(x: 80, y: 240), withAttributes: [.foregroundColor: attrs[.foregroundColor]!, .font: UIFont.systemFont(ofSize: 30)])
        }
    }
}
