// swift-tools-version: 5.9
// SPDX-License-Identifier: Apache-2.0
import PackageDescription

let package = Package(
    name: "InstallTally",
    platforms: [.iOS("16.1")],
    products: [.library(name: "InstallTally", targets: ["InstallTally"])],
    targets: [
        .target(
            name: "InstallTally",
            path: "packages/fpmeasure_flutter/ios",
            exclude: ["QUALITY.md"],
            resources: [.process("PrivacyInfo.xcprivacy")]
        ),
        .testTarget(
            name: "InstallTallyTests",
            dependencies: ["InstallTally"],
            path: "packages/fpmeasure_flutter/test",
            exclude: ["fpmeasure_test.dart"],
            sources: ["QualityChecks.swift", "SwiftPackageTests.swift"]
        )
    ]
)
