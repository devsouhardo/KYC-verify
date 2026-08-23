import Foundation

#if canImport(CoreGraphics)
import CoreGraphics
#endif
#if canImport(ImageIO)
import ImageIO
#endif

/// The two-signal on-device capture gate shared by the Android SDK, Web SDK,
/// and server grader.  Keep this arithmetic deliberately boring: replacing it
/// with a Vision blur classifier would give each platform a different scale.
public enum CaptureQuality {
    /// The gate is measured on a small image so it can run for every preview frame.
    public static let analysisMaxSide = 320

    /// Luminance at or above this value counts as a saturated pixel.
    private static let bright = 245

    public static func score(
        blurVariance: Double,
        glareRatio: Double,
        policy: QualityPolicy
    ) -> Quality {
        var warnings: [QualityWarning] = []
        if blurVariance < policy.blurMin { warnings.append(.blur) }
        if glareRatio > policy.glareMax { warnings.append(.glare) }
        return Quality(blurVariance: blurVariance, glareRatio: glareRatio, warnings: warnings)
    }

    /// Measure the Y/luma plane from a camera frame.
    ///
    /// AVFoundation's bi-planar YUV output has one byte per luma pixel, but
    /// its row stride is often wider than the visible image.  Reading by the
    /// supplied stride is therefore part of the parity contract.
    public static func measureLuma(
        _ luma: Data,
        width: Int,
        height: Int,
        rowStride: Int,
        policy: QualityPolicy
    ) -> Quality {
        measureLuma(Array(luma), width: width, height: height, rowStride: rowStride, policy: policy)
    }

    /// Array overload used by the AVFoundation delegate and callers that
    /// already hold a plane in a byte buffer.
    public static func measureLuma(
        _ luma: [UInt8],
        width: Int,
        height: Int,
        rowStride: Int,
        policy: QualityPolicy
    ) -> Quality {
        guard width > 0, height > 0, rowStride >= width,
              luma.count >= rowStride * height else {
            return Quality(blurVariance: 0, glareRatio: 0, warnings: [.blur])
        }

        let scale = min(1.0, Double(analysisMaxSide) / Double(max(width, height)))
        // Java Math.round, used by Android, rounds positive halves upward.
        let analysisWidth = max(1, Int((Double(width) * scale).rounded(.toNearestOrAwayFromZero)))
        let analysisHeight = max(1, Int((Double(height) * scale).rounded(.toNearestOrAwayFromZero)))

        // Nearest-neighbour downsampling is intentional.  A box filter would
        // soften the edges whose variance is the blur signal.
        var gray = [Double](repeating: 0, count: analysisWidth * analysisHeight)
        var brightCount = 0
        for y in 0..<analysisHeight {
            let sourceY = min(height - 1, (y * height) / analysisHeight)
            let sourceRow = sourceY * rowStride
            for x in 0..<analysisWidth {
                let sourceX = min(width - 1, (x * width) / analysisWidth)
                let value = Double(luma[sourceRow + sourceX])
                gray[y * analysisWidth + x] = value
                if Int(value) >= bright { brightCount += 1 }
            }
        }

        // Four-neighbour Laplacian variance, exactly as Android's gate.
        var sum = 0.0
        var sumSquares = 0.0
        var count = 0
        if analysisWidth >= 3, analysisHeight >= 3 {
            for y in 1..<(analysisHeight - 1) {
                let row = y * analysisWidth
                for x in 1..<(analysisWidth - 1) {
                    let lap = 4 * gray[row + x]
                        - gray[row + x - 1]
                        - gray[row + x + 1]
                        - gray[row - analysisWidth + x]
                        - gray[row + analysisWidth + x]
                    sum += lap
                    sumSquares += lap * lap
                    count += 1
                }
            }
        }

        let mean = count > 0 ? sum / Double(count) : 0
        let variance = count > 0 ? max(0, sumSquares / Double(count) - mean * mean) : 0
        let glareRatio = Double(brightCount) / Double(gray.count)
        return score(blurVariance: variance, glareRatio: glareRatio, policy: policy)
    }

    /// Decode only a thumbnail before measuring.  No full-resolution bitmap
    /// is retained, and the caller can immediately discard the JPEG buffer.
    public static func measureJpeg(_ jpeg: Data, policy: QualityPolicy) -> Quality {
        guard let decoded = decodeLuma(jpeg, maxSide: analysisMaxSide) else {
            return Quality(blurVariance: 0, glareRatio: 0, warnings: [.blur])
        }
        return measureLuma(decoded.luma, width: decoded.width, height: decoded.height,
                           rowStride: decoded.width, policy: policy)
    }

    /// A frame captured while a camera is waking up is black and should be
    /// retried rather than spent. Undecodable data is black by definition.
    public static func isBlack(_ jpeg: Data) -> Bool {
        guard let decoded = decodeLuma(jpeg, maxSide: 16), !decoded.luma.isEmpty else { return true }
        let mean = Double(decoded.luma.reduce(0, { $0 + Int($1) })) / Double(decoded.luma.count)
        return mean < 10
    }

    private struct DecodedLuma {
        let luma: [UInt8]
        let width: Int
        let height: Int
    }

    private static func decodeLuma(_ jpeg: Data, maxSide: Int) -> DecodedLuma? {
#if canImport(CoreGraphics) && canImport(ImageIO)
        guard let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(
                source,
                0,
                [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceThumbnailMaxPixelSize: maxSide,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                ] as CFDictionary
              ), image.width > 0, image.height > 0 else { return nil }

        let width = image.width
        let height = image.height
        var rgba = [UInt8](repeating: 0, count: width * height * 4)
        guard let context = CGContext(
            data: &rgba,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: width * 4,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        context.interpolationQuality = .none
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))

        var luma = [UInt8](repeating: 0, count: width * height)
        for index in 0..<(width * height) {
            let offset = index * 4
            let value = 0.299 * Double(rgba[offset])
                + 0.587 * Double(rgba[offset + 1])
                + 0.114 * Double(rgba[offset + 2])
            luma[index] = UInt8(max(0, min(255, Int(value))))
        }
        return DecodedLuma(luma: luma, width: width, height: height)
#else
        // The package's Linux build is a contract/unit-test build only; the
        // real iOS target has ImageIO and takes this decoder path.
        _ = jpeg
        _ = maxSide
        return nil
#endif
    }
}

/// Fetched from `GET /j/session`; never baked into the SDK binary.
public struct QualityPolicy: Equatable, Sendable {
    public let blurMin: Double
    public let glareMax: Double

    public init(blurMin: Double, glareMax: Double) {
        self.blurMin = blurMin
        self.glareMax = glareMax
    }
}

public enum QualityWarning: String, Equatable, Sendable {
    case blur
    case glare
}

public struct Quality: Equatable, Sendable {
    public let blurVariance: Double
    public let glareRatio: Double
    public let warnings: [QualityWarning]

    public init(blurVariance: Double, glareRatio: Double, warnings: [QualityWarning]) {
        self.blurVariance = blurVariance
        self.glareRatio = glareRatio
        self.warnings = warnings
    }

    public var ok: Bool { warnings.isEmpty }
}

/// Applicant-facing wording: show a retake instruction, never a score.
public func qualityMessage(_ warnings: [QualityWarning]) -> String {
    let hasBlur = warnings.contains(.blur)
    let hasGlare = warnings.contains(.glare)
    switch (hasBlur, hasGlare) {
    case (true, true):
        return "This photo is blurry and has too much glare. Hold still and move away from bright reflections, then retake it."
    case (true, false):
        return "This photo looks blurry. Hold still and retake it in good light."
    case (false, true):
        return "There is too much glare on this photo. Move away from bright reflections and retake it."
    case (false, false):
        return ""
    }
}
