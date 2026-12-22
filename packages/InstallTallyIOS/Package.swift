// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "InstallTallyIOS",
    platforms: [.iOS("16.1")],
    products: [.library(name: "InstallTallyIOS", targets: ["InstallTallyIOS"])],
    targets: [
        .target(name: "InstallTallyIOS"),
        .testTarget(name: "InstallTallyIOSTests", dependencies: ["InstallTallyIOS"])
    ]
)
