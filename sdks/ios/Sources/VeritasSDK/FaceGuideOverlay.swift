#if canImport(UIKit)
import UIKit

/// Applicant-facing selfie guide. It communicates only state and direction:
/// scores and internal liveness vocabulary never reach the screen.
public final class FaceGuideOverlay: UIView {
    private let scrim = UIColor.black.withAlphaComponent(0.55)
    private let border = CAShapeLayer()
    private var phase: LivenessCapture.Phase = .holdStill
    private var challenge: FaceChallenge?

    public override init(frame: CGRect) {
        super.init(frame: frame)
        configure()
    }

    public required init?(coder: NSCoder) {
        super.init(coder: coder)
        configure()
    }

    private func configure() {
        isOpaque = false
        isAccessibilityElement = true
        border.fillColor = UIColor.clear.cgColor
        border.lineWidth = 5
        border.strokeColor = UIColor.white.cgColor
        layer.addSublayer(border)
        accessibilityLabel = "Keep your face inside the oval"
    }

    /// Drive directly from `LivenessCapture.start(onPhase:onResult:)`.
    public func show(phase: LivenessCapture.Phase, challenge: FaceChallenge?) {
        self.phase = phase
        self.challenge = challenge
        border.strokeColor = phase == .turn ? UIColor.systemGreen.cgColor : UIColor.white.cgColor
        accessibilityLabel = label(for: phase, challenge: challenge)
        setNeedsDisplay()
    }

    /// Oval guide in overlay coordinates.
    public func guide() -> CGRect {
        let width = bounds.width * 0.62
        let height = width * 1.35
        return CGRect(
            x: (bounds.width - width) / 2,
            y: (bounds.height - height) / 2,
            width: width,
            height: height
        )
    }

    public override func layoutSubviews() {
        super.layoutSubviews()
        let oval = guide()
        border.path = UIBezierPath(ovalIn: oval).cgPath
    }

    public override func draw(_ rect: CGRect) {
        guard let context = UIGraphicsGetCurrentContext() else { return }
        let oval = guide()
        context.saveGState()
        context.setFillColor(scrim.cgColor)
        context.fill(bounds)
        context.setBlendMode(.clear)
        context.fillEllipse(in: oval)
        context.restoreGState()

        guard phase == .turn, let prompt = challenge?.prompt else { return }
        let left = prompt == "turn_left"
        let width = bounds.width * 0.55
        let gradientRect = left
            ? CGRect(x: 0, y: 0, width: width, height: bounds.height)
            : CGRect(x: bounds.width - width, y: 0, width: width, height: bounds.height)
        let colors = left
            ? [UIColor.systemGreen.withAlphaComponent(0.45).cgColor, UIColor.clear.cgColor]
            : [UIColor.clear.cgColor, UIColor.systemGreen.withAlphaComponent(0.45).cgColor]
        if let gradient = CGGradient(
            colorsSpace: CGColorSpaceCreateDeviceRGB(),
            colors: colors as CFArray,
            locations: [0, 1]
        ) {
            context.saveGState()
            context.addRect(gradientRect)
            context.clip()
            let start = left
                ? CGPoint(x: gradientRect.minX, y: gradientRect.midY)
                : CGPoint(x: gradientRect.maxX, y: gradientRect.midY)
            let end = left
                ? CGPoint(x: gradientRect.maxX, y: gradientRect.midY)
                : CGPoint(x: gradientRect.minX, y: gradientRect.midY)
            context.drawLinearGradient(gradient, start: start, end: end, options: [])
            context.restoreGState()
        }

        let center = CGPoint(x: left ? bounds.width * 0.12 : bounds.width * 0.88, y: bounds.midY)
        let direction: CGFloat = left ? -1 : 1
        let arm = bounds.height * 0.045
        let arrow = UIBezierPath()
        arrow.move(to: CGPoint(x: center.x - direction * arm * 0.7, y: center.y - arm))
        arrow.addLine(to: CGPoint(x: center.x + direction * arm * 0.7, y: center.y))
        arrow.addLine(to: CGPoint(x: center.x - direction * arm * 0.7, y: center.y + arm))
        UIColor.systemGreen.setStroke()
        arrow.lineWidth = 8
        arrow.lineCapStyle = .round
        arrow.lineJoinStyle = .round
        arrow.stroke()

        // Keep the static state visible when Reduce Motion is enabled. The
        // overlay intentionally does not add a pulse animation in that mode.
        _ = UIAccessibility.isReduceMotionEnabled
    }

    private func label(for phase: LivenessCapture.Phase, challenge: FaceChallenge?) -> String {
        switch phase {
        case .turn:
            return challenge.map { promptMessage($0.prompt) } ?? "Follow the on-screen prompt"
        case .checking:
            return "Checking"
        case .holdStill:
            return "Keep your face inside the oval"
        }
    }
}

#if canImport(SwiftUI)
import SwiftUI

public struct FaceGuideOverlayView: UIViewRepresentable {
    public var phase: LivenessCapture.Phase
    public var challenge: FaceChallenge?

    public init(phase: LivenessCapture.Phase, challenge: FaceChallenge? = nil) {
        self.phase = phase
        self.challenge = challenge
    }

    public func makeUIView(context: Context) -> FaceGuideOverlay {
        FaceGuideOverlay(frame: .zero)
    }

    public func updateUIView(_ view: FaceGuideOverlay, context: Context) {
        view.show(phase: phase, challenge: challenge)
    }
}
#endif
#endif
