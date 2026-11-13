// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "iPhoneStudioCam",
    platforms: [
        .iOS(.v15)
    ],
    products: [
        .executable(
            name: "iPhoneStudioCam",
            targets: ["iPhoneStudioCam"]
        )
    ],
    targets: [
        .executableTarget(
            name: "iPhoneStudioCam",
            path: "Sources",
            resources: [
                .process("Resources")
            ]
        )
    ]
)
