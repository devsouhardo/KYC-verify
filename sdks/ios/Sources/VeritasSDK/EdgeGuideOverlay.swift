#if canImport(UIKit)
import UIKit

/// ID-1 document edge guide (85.6 × 54 mm) drawn above an AVCapture preview.
/// The border communicates only readiness, never a quality score.
public final class EdgeGuideOverlay: UIView {
    private let aspect = 85.6 / 54.0
    private let scrim = UIColor.black.withAlphaComponent(0.55)
    private let border = CAShapeLayer()

    public var quality: Quality? {
        didSet {
            border.strokeColor = (quality?.ok == true ? UIColor.systemGreen : UIColor.white).cgColor
            accessibilityLabel = quality?.ok == true
                ? "Document framed and ready"
                : "Line the document up inside the frame"
            setNeedsDisplay()
        }
    }

    public override init(frame: CGRect) {
        super.init(frame: frame)
        isOpaque = false
        isAccessibilityElement = true
        border.fillColor = UIColor.clear.cgColor
        border.lineWidth = 4
        border.strokeColor = UIColor.white.cgColor
        layer.addSublayer(border)
        accessibilityLabel = "Line the document up inside the frame"
    }

    public required init?(coder: NSCoder) {
        super.init(coder: coder)
        isOpaque = false
        isAccessibilityElement = true
        border.fillColor = UIColor.clear.cgColor
        border.lineWidth = 4
        border.strokeColor = UIColor.white.cgColor
        layer.addSublayer(border)
        accessibilityLabel = "Line the document up inside the frame"
    }

    /// The card window in overlay coordinates; also useful as a crop hint.
    public func guide() -> CGRect {
        let margin = bounds.width * 0.06
        let width = bounds.width - 2 * margin
        let height = width / aspect
        let top = (bounds.height - height) / 2
        return CGRect(x: margin, y: top, width: width, height: height)
    }

    public override func layoutSubviews() {
        super.layoutSubviews()
        let rect = guide()
        border.path = UIBezierPath(roundedRect: rect, cornerRadius: rect.height * 0.06).cgPath
    }

    public override func draw(_ rect: CGRect) {
        guard let context = UIGraphicsGetCurrentContext() else { return }
        let window = guide()
        context.setFillColor(scrim.cgColor)
        context.fill(CGRect(x: 0, y: 0, width: bounds.width, height: window.minY))
        context.fill(CGRect(x: 0, y: window.maxY, width: bounds.width, height: bounds.height - window.maxY))
        context.fill(CGRect(x: 0, y: window.minY, width: window.minX, height: window.height))
        context.fill(CGRect(x: window.maxX, y: window.minY, width: bounds.width - window.maxX, height: window.height))
    }
}

#if canImport(SwiftUI)
import SwiftUI

/// SwiftUI bridge for apps that compose their camera screen declaratively.
public struct EdgeGuideOverlayView: UIViewRepresentable {
    @Binding public var quality: Quality?

    public init(quality: Binding<Quality?>) {
        _quality = quality
    }

    public func makeUIView(context: Context) -> EdgeGuideOverlay {
        EdgeGuideOverlay(frame: .zero)
    }

    public func updateUIView(_ view: EdgeGuideOverlay, context: Context) {
        view.quality = quality
    }
}
#endif
#endif
