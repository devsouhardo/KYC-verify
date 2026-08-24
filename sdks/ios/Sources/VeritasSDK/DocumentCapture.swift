import Foundation

#if canImport(AVFoundation)
import AVFoundation
import CoreMedia
import CoreVideo
#endif

public enum CaptureError: Error, Equatable, LocalizedError {
    case cameraUnavailable
    case notConfigured
    case alreadyCapturing
    case imageEncodingFailed

    public var errorDescription: String? {
        switch self {
        case .cameraUnavailable: return "The back camera is unavailable."
        case .notConfigured: return "The document camera is not configured."
        case .alreadyCapturing: return "A document capture is already in progress."
        case .imageEncodingFailed: return "The camera could not encode a JPEG."
        }
    }
}

#if canImport(AVFoundation)
/// AVFoundation document capture: preview analysis, a final still re-check,
/// and a direct signed PUT. This class never writes an image to disk.
@available(iOS 14.0, macOS 10.15, *)
public final class DocumentCapture: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate, AVCapturePhotoCaptureDelegate {
    public let client: JourneyClient
    public let policy: QualityPolicy?
    public let offlineQueue: OfflineUploadQueue

    public private(set) var latest: Quality?
    /// Test-visible invariant: the temporary upload buffer is purged on every
    /// accepted, rejected, or failed upload path.
    internal private(set) var lastBufferWasPurged = false

    private let captureSession = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "com.veritas.sdk.document-capture")
    private let analysisQueue = DispatchQueue(label: "com.veritas.sdk.document-analysis")
    private let photoOutput = AVCapturePhotoOutput()
    private let videoOutput = AVCaptureVideoDataOutput()
    private var configured = false
    private var pendingCapture: ((String, String?, [(Double, Double)]?, OfflineContinuationStage, (Result<Quality, Error>) -> Void))?

    public init(client: JourneyClient, policy: QualityPolicy?, offlineQueue: OfflineUploadQueue? = nil) {
        self.client = client
        self.policy = policy
        self.offlineQueue = offlineQueue ?? OfflineUploadQueue(client: client)
        super.init()
    }

    /// Configure the back-camera preview and analysis stream. The host app is
    /// responsible for requesting camera permission before this call.
    public func configure() throws {
        guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
              let input = try? AVCaptureDeviceInput(device: device),
              captureSession.canAddInput(input),
              captureSession.canAddOutput(videoOutput),
              captureSession.canAddOutput(photoOutput) else {
            throw CaptureError.cameraUnavailable
        }

        sessionQueue.sync {
            captureSession.beginConfiguration()
            captureSession.sessionPreset = .hd1280x720
            captureSession.addInput(input)
            videoOutput.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
            ]
            videoOutput.alwaysDiscardsLateVideoFrames = true
            videoOutput.setSampleBufferDelegate(self, queue: analysisQueue)
            captureSession.addOutput(videoOutput)
            captureSession.addOutput(photoOutput)
            if photoOutput.isHighResolutionCaptureEnabled == false {
                photoOutput.isHighResolutionCaptureEnabled = true
            }
            captureSession.commitConfiguration()
            configured = true
        }
    }

    /// A preview layer that the host can add to any UIKit view's layer.
    public func makePreviewLayer() -> AVCaptureVideoPreviewLayer {
        let layer = AVCaptureVideoPreviewLayer(session: captureSession)
        layer.videoGravity = .resizeAspectFill
        return layer
    }

    public func start() throws {
        guard configured else { throw CaptureError.notConfigured }
        sessionQueue.async { [captureSession] in
            if !captureSession.isRunning { captureSession.startRunning() }
        }
    }

    public func stop() {
        sessionQueue.async { [captureSession] in
            if captureSession.isRunning { captureSession.stopRunning() }
        }
    }

    /// Score a camera sample's Y plane. This is public for host apps that use
    /// their own preview surface but want the exact SDK gate.
    public func measure(_ sampleBuffer: CMSampleBuffer) -> Quality? {
        guard let policy,
              let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return nil }
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let address = CVPixelBufferGetBaseAddressOfPlane(pixelBuffer, 0) else { return nil }
        let width = CVPixelBufferGetWidthOfPlane(pixelBuffer, 0)
        let height = CVPixelBufferGetHeightOfPlane(pixelBuffer, 0)
        let stride = CVPixelBufferGetBytesPerRowOfPlane(pixelBuffer, 0)
        let bytes = Data(bytes: address, count: stride * height)
        return CaptureQuality.measureLuma(bytes, width: width, height: height, rowStride: stride, policy: policy)
    }

    public func captureAndUpload(
        kind: String,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        continuationStage: OfflineContinuationStage = .extract,
        completion: @escaping (Result<Quality, Error>) -> Void
    ) {
        guard configured else { finish(.failure(CaptureError.notConfigured), completion: completion); return }
        sessionQueue.async { [weak self] in
            guard let self else { return }
            guard self.pendingCapture == nil else {
                self.finish(.failure(CaptureError.alreadyCapturing), completion: completion)
                return
            }
            self.pendingCapture = (kind, docType, corners, continuationStage, completion)
            let settings = AVCapturePhotoSettings(format: [AVVideoCodecKey: AVVideoCodecType.jpeg])
            settings.isHighResolutionPhotoEnabled = true
            self.photoOutput.capturePhoto(with: settings, delegate: self)
        }
    }

    /// Upload an already encoded still. It is internal in spirit but public so
    /// an app with a custom camera can still use the same gate and signed PUT.
    public func upload(
        kind: String,
        jpeg: Data,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        continuationStage: OfflineContinuationStage = .extract,
        completion: @escaping (Result<Quality, Error>) -> Void
    ) {
        lastBufferWasPurged = false
        let buffer = UploadBuffer(jpeg)
        let quality = policy.map { CaptureQuality.measureJpeg(buffer.data, policy: $0) }
            ?? Quality(blurVariance: 0, glareRatio: 0, warnings: [])
        guard quality.ok else {
            buffer.purge()
            lastBufferWasPurged = buffer.isPurged
            finish(.success(quality), completion: completion)
            return
        }

        client.putOrQueue(kind: kind, docType: docType, corners: corners, jpeg: buffer.data, queue: offlineQueue,
                          stage: continuationStage) { [weak self] result in
            guard let self else { return }
            buffer.purge()
            self.lastBufferWasPurged = buffer.isPurged
            switch result {
            case .success: self.finish(.success(quality), completion: completion)
            case .failure(let error): self.finish(.failure(error), completion: completion)
            }
        }
    }

    public func release() {
        stop()
        sessionQueue.sync {
            if configured { captureSession.inputs.forEach { captureSession.removeInput($0) } }
            captureSession.outputs.forEach { captureSession.removeOutput($0) }
            configured = false
        }
    }

    public func captureOutput(
        _ output: AVCaptureOutput,
        didOutput sampleBuffer: CMSampleBuffer,
        from connection: AVCaptureConnection
    ) {
        guard let quality = measure(sampleBuffer) else { return }
        latest = quality
        DispatchQueue.main.async { [weak self] in
            self?.onQuality?(quality)
        }
    }

    /// Set by the host to drive the edge guide and shutter enabled state.
    public var onQuality: ((Quality) -> Void)?

    public func photoOutput(
        _ output: AVCapturePhotoOutput,
        didFinishProcessingPhoto photo: AVCapturePhoto,
        error: Error?
    ) {
        sessionQueue.async { [weak self] in
            guard let self, let pending = self.pendingCapture else { return }
            self.pendingCapture = nil
            if let error {
                self.finish(.failure(error), completion: pending.4)
                return
            }
            guard let data = photo.fileDataRepresentation() else {
                self.finish(.failure(CaptureError.imageEncodingFailed), completion: pending.4)
                return
            }
            self.upload(kind: pending.0, jpeg: data, docType: pending.1, corners: pending.2,
                        continuationStage: pending.3, completion: pending.4)
        }
    }

    private func finish(_ result: Result<Quality, Error>, completion: @escaping (Result<Quality, Error>) -> Void) {
        DispatchQueue.main.async { completion(result) }
    }
}

#else

/// Linux can build and run the package's arithmetic/HTTP tests, but has no
/// AVFoundation camera runtime. Keep the upload API available for that build;
/// the iOS target above supplies the real camera implementation.
public final class DocumentCapture {
    public let client: JourneyClient
    public let policy: QualityPolicy?
    public let offlineQueue: OfflineUploadQueue
    public private(set) var latest: Quality?
    internal private(set) var lastBufferWasPurged = false
    public var onQuality: ((Quality) -> Void)?

    public init(client: JourneyClient, policy: QualityPolicy?, offlineQueue: OfflineUploadQueue? = nil) {
        self.client = client
        self.policy = policy
        self.offlineQueue = offlineQueue ?? OfflineUploadQueue(client: client)
    }

    public func configure() throws { throw CaptureError.cameraUnavailable }
    public func start() throws { throw CaptureError.cameraUnavailable }
    public func stop() {}
    public func release() {}

    public func captureAndUpload(
        kind: String,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        continuationStage: OfflineContinuationStage = .extract,
        completion: @escaping (Result<Quality, Error>) -> Void
    ) {
        _ = kind
        _ = docType
        _ = corners
        _ = continuationStage
        completion(.failure(CaptureError.cameraUnavailable))
    }

    public func upload(
        kind: String,
        jpeg: Data,
        docType: String? = nil,
        corners: [(Double, Double)]? = nil,
        continuationStage: OfflineContinuationStage = .extract,
        completion: @escaping (Result<Quality, Error>) -> Void
    ) {
        lastBufferWasPurged = false
        let buffer = UploadBuffer(jpeg)
        let quality = policy.map { CaptureQuality.measureJpeg(buffer.data, policy: $0) }
            ?? Quality(blurVariance: 0, glareRatio: 0, warnings: [])
        guard quality.ok else {
            buffer.purge()
            lastBufferWasPurged = buffer.isPurged
            completion(.success(quality))
            return
        }
        client.putOrQueue(kind: kind, docType: docType, corners: corners, jpeg: buffer.data, queue: offlineQueue,
                          stage: continuationStage) { [weak self] result in
            guard let self else { return }
            buffer.purge()
            self.lastBufferWasPurged = buffer.isPurged
            switch result {
            case .success: completion(.success(quality))
            case .failure(let error): completion(.failure(error))
            }
        }
    }
}

#endif

private final class UploadBuffer {
    var data: Data
    private(set) var isPurged = false

    init(_ data: Data) { self.data = data }

    func purge() {
        guard !data.isEmpty else { isPurged = true; return }
        data.resetBytes(in: data.startIndex..<data.endIndex)
        data.removeAll(keepingCapacity: false)
        isPurged = true
    }
}
