// SPDX-License-Identifier: Apache-2.0
import XCTest
@testable import InstallTally

final class SwiftPackageTests: XCTestCase {
    func testQualityStateMachine() {
        QualityChecks.main()
    }

    func testUpgradeAndRestart() {
        let suite = "quality-tests-" + UUID().uuidString
        let db = UserDefaults(suiteName: suite)!
        defer { db.removePersistentDomain(forName: suite) }
        var now = Date()
        var updates: [Int] = []
        func make(_ newInstall: Bool) -> InstallTallyQuality {
            InstallTallyQuality(defaults: db, enabled: [.onboarding, .returnDayOne],
                                isNewInstall: newInstall, now: { now }) { value, done in
                updates.append(value.fine)
                done(true)
            }
        }
        let upgrade = make(false)
        upgrade.consent(true)
        upgrade.foreground()
        XCTAssertTrue(updates.isEmpty)
        db.removePersistentDomain(forName: suite)
        let fresh = make(true)
        fresh.consent(true)
        fresh.foreground()
        fresh.record(.onboarding)
        now.addTimeInterval(86400)
        let restart = make(false)
        restart.consent(true)
        restart.foreground()
        XCTAssertEqual(updates, [0, 1, 5])
    }
}
