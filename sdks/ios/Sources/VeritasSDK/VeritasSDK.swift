import Foundation

/// Event names and payloads are copy-exact with the Web SDK — see
/// sdks/README-contract.md. Capture (AVFoundation) lands in G8.4/G8.5.
public enum VeritasEvent: Equatable {
    case ready(status: String)
    case step(name: String)
    case completed(status: String)
    case error(code: String)
}

public struct VeritasSDK {
    public static let version = "0.1.0"

    public let token: String

    public init(token: String) {
        self.token = token
    }
}
