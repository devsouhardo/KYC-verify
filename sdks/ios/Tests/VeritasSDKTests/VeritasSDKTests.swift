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
        XCTAssertEqual(fake.uploads["doc-front"], jpeg)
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

    private func bootstrap() throws -> Bootstrap {
        try waitForJourneyResult { done in client.bootstrap(completion: done) }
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
}

private final class FakeJourneyServer {
    var quality = QualityPolicy(blurMin: 180, glareMax: 0.08)
    var conflict = false
    var uploads: [String: Data] = [:]
    var lastUploadHeaders: [String: String] = [:]

    func handle(_ request: URLRequest) -> (Int, [String: String], Data) {
        guard let url = request.url else { return (500, [:], Data()) }
        let path = url.path
        if conflict && path == "/j/session" {
            return json(status: 409, object: ["error": ["code": "bad_state", "message": "Already advanced."]])
        }
        if request.httpMethod == "GET", path == "/j/session" {
            return json(status: 200, object: [
                "status": "created",
                "locale": "en",
                "documents": ["bd_nid_smart"],
                "steps": ["welcome", "capture"],
                "quality": ["blur_min": quality.blurMin, "glare_max": quality.glareMax],
            ])
        }
        if request.httpMethod == "POST", path == "/j/upload-url" {
            return json(status: 200, object: [
                "url": "http://fake.local/gcs/doc-front.jpg",
                "path": "fake-session/doc-front.jpg",
                "headers": ["x-goog-content-length-range": "0,8388608", "X-Test-Signed": "preserve-me"],
            ])
        }
        if request.httpMethod == "PUT", path == "/gcs/doc-front.jpg" {
            uploads["doc-front"] = request.httpBody ?? request.httpBodyStream.flatMap { stream in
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
        if request.httpMethod == "POST", path == "/j/confirm" {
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
