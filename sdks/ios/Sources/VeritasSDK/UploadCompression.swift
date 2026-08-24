import Foundation

#if canImport(CoreGraphics) && canImport(ImageIO)
import CoreGraphics
import ImageIO
#endif

/** JPEG encoding policy shared by direct and background uploads. */
public enum UploadCompression {
    public static func jpeg(_ data: Data, kind: String) -> Data {
#if canImport(CoreGraphics) && canImport(ImageIO)
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { return data }
        let output = NSMutableData()
        // The package supports macOS 10.15, where UniformTypeIdentifiers is
        // unavailable; ImageIO accepts the legacy public.jpeg identifier on
        // both the iOS and macOS deployment targets.
        let type = "public.jpeg" as CFString
        guard let destination = CGImageDestinationCreateWithData(output, type, 1, nil) else { return data }
        let quality = kind == "selfie" ? 0.55 : 0.78
        CGImageDestinationAddImage(destination, image, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
        guard CGImageDestinationFinalize(destination) else { return data }
        let compressed = output as Data
        return compressed.count < data.count ? compressed : data
#else
        // Foundation-only package builds have no image codec; device targets
        // use ImageIO above, while protocol tests still retain their fixture.
        return data
#endif
    }
}
