import Foundation

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Event names and payloads are copy-exact with the Web SDK — see
/// sdks/README-contract.md. Payloads contain status strings only.
public enum VeritasEvent: Equatable {
    case ready(status: String)
    case step(name: String)
    case completed(status: String)
    case error(code: String)
}

public struct VeritasSDK {
    /// G8.4 adds document capture while retaining the G8.1 token/event API.
    public static let version = "0.2.0"

    public let token: String

    public init(token: String) {
        self.token = token
    }

    /// Build the session-token client used by native capture screens.
    public func journeyClient(baseURL: URL, session: URLSession = .shared) -> JourneyClient {
        JourneyClient(baseURL: baseURL, token: token, session: session)
    }
}
