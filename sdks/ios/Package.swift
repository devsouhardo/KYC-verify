// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "VeritasSDK",
    platforms: [.iOS(.v14)],
    products: [
        .library(name: "VeritasSDK", targets: ["VeritasSDK"])
    ],
    targets: [
        .target(name: "VeritasSDK"),
        .testTarget(name: "VeritasSDKTests", dependencies: ["VeritasSDK"]),
    ]
)
