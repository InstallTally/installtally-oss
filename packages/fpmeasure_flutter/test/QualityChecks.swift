import Foundation

#if SWIFT_PACKAGE
@testable import InstallTally
#else
@main
struct StandaloneChecks {
    static func main() { QualityChecks.main() }
}
#endif
struct QualityChecks {
    static func main() {
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        let suite = "quality-tests-" + UUID().uuidString
        let db = UserDefaults(suiteName: suite)!
        defer { db.removePersistentDomain(forName: suite) }
        var now = start
        var sent: [Int] = []
        var completions: [(Bool) -> Void] = []
        func make(_ enabled: Set<QualityEvent> = Set(QualityEvent.allCases)) -> InstallTallyQuality {
            let instance = InstallTallyQuality(defaults: db, enabled: enabled, now: { now }) { value, done in
                sent.append(value.fine)
                completions.append(done)
            }
            return instance
        }
        let q = make()
        q.foreground()
        q.record(.trial)
        precondition(sent.isEmpty)
        q.consent(true)
        q.record(.onboarding)
        q.record(.onboarding)
        precondition(sent == [0])
        completions.removeFirst()(true)
        precondition(sent == [0,1])
        completions.removeFirst()(true)
        q.record(.trial)
        precondition(sent.last == 5 + 1)
        completions.removeFirst()(true)
        let delayed = make()
        delayed.foreground()
        now = start.addingTimeInterval(86400)
        delayed.consent(true)
        precondition(sent.last == 6, "Consent alone is not a D1 return")
        let cold = make()
        cold.consent(true)
        precondition(sent.last == 6, "A silent launch is not a D1 return")
        cold.foreground()
        precondition(sent.last == 11)
        completions.removeFirst()(false)
        cold.foreground()
        precondition(sent.suffix(2) == [11,11])
        cold.record(.paid)
        cold.consent(false)
        completions.removeFirst()(true)
        precondition(sent.last == 11)
        cold.record(.paid)
        precondition(sent.last == 11)
        now = start.addingTimeInterval(172800)
        cold.consent(true)
        cold.foreground()
        precondition(sent.last == 11)
        db.removePersistentDomain(forName: suite)
        sent.removeAll()
        now = start
        let restricted = make([.onboarding])
        restricted.foreground()
        restricted.consent(true)
        completions.removeFirst()(true)
        restricted.record(.paid)
        now = start.addingTimeInterval(86400)
        restricted.record(.onboarding)
        restricted.foreground()
        precondition(sent == [0])
        now = start.addingTimeInterval(172800)
        let expired = make()
        expired.consent(true)
        expired.record(.paid)
        precondition(sent == [0])
        precondition(db.object(forKey: "installtally.v1.sent") == nil, "Discard expired event state")
        db.removePersistentDomain(forName: suite)
        db.set(true, forKey: "flutter.existing")
        make().consent(true)
        precondition(sent == [0])
        let values = (0..<16).map { QualityValue(mask: $0) }
        precondition(Set(values.map(\.fine)).count == 16)
        for mask in 0..<16 {
            precondition(QualityValue.events(fine: values[mask].fine) ==
                Set(QualityEvent.allCases.filter { $0.bit & mask != 0 }))
        }
        precondition(QualityValue.events(fine: 16) == nil)
        for mask in 0..<16 {
            for event in QualityEvent.allCases where mask & event.bit == 0 {
                precondition(values[mask].fine < values[mask | event.bit].fine)
                precondition(values[mask].coarse <= values[mask | event.bit].coarse)
            }
        }
        print("PASS quality mapping, consent, retry, cold start, expiry and upgrades")
    }
}
