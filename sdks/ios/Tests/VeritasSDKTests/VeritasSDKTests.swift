import XCTest
@testable import VeritasSDK

final class VeritasSDKTests: XCTestCase {
    func testInitHoldsToken() {
        let sdk = VeritasSDK(token: "tok_test")
        XCTAssertEqual(sdk.token, "tok_test")
    }
}
