// SPDX-License-Identifier: Apache-2.0
import Foundation
#if os(iOS) && !targetEnvironment(macCatalyst)
import StoreKit
import UIKit
#if canImport(Flutter)
import Flutter
#endif
#endif

/// Stable v1 wire format. Disable optional events without renumbering them.
public enum QualityEvent: String, CaseIterable, Sendable {
    case onboarding, returnDayOne, trial, paid

    var bit: Int {
        switch self {
        case .onboarding: return 1
        case .returnDayOne: return 2
        case .trial: return 4
        case .paid: return 8
        }
    }
}

struct QualityValue {
    // Index is the local event mask. Every strict superset has a higher code.
    static let codes = [0, 1, 2, 5, 3, 6, 7, 11, 4, 8, 9, 12, 10, 13, 14, 15]
    let fine: Int
    let coarse: Int

    static func events(fine: Int) -> Set<QualityEvent>? {
        guard let mask = codes.firstIndex(of: fine) else { return nil }
        return Set(QualityEvent.allCases.filter { $0.bit & mask != 0 })
    }

    init(mask: Int) {
        fine = Self.codes[mask]
        // A coarse postback still answers the primary qualification question.
        coarse = mask & 1 == 0 ? 0 : (mask & 12 == 0 ? 1 : 2)
    }
}

/// One instance per app process. Call on the main thread. No network client,
/// ad identifier, attribution token, analytics properties or user identifiers.
final class InstallTallyQuality {
    typealias Submit = (QualityValue, @escaping (Bool) -> Void) -> Void
    private enum Key {
        static let first = "installtally.v1.first"
        static let mask = "installtally.v1.mask"
        static let sent = "installtally.v1.sent"
    }

    private let defaults: UserDefaults
    private let enabled: Set<QualityEvent>
    private let now: () -> Date
    private let submit: Submit
    private let first: Date
    private let openedAt: Date
    private var lastForeground: Date?
    private var granted = false
    private var inFlight = false
    private var generation = 0

    init(defaults: UserDefaults, enabled: Set<QualityEvent>,
         isNewInstall: Bool? = nil,
         now: @escaping () -> Date, submit: @escaping Submit) {
        self.defaults = defaults
        self.enabled = enabled
        self.now = now
        self.submit = submit
        openedAt = now()
        if let saved = defaults.object(forKey: Key.first) as? Date {
            first = saved
        } else {
            // Native apps provide their own upgrade check. Only standalone
            // Flutter hosts need the legacy preference heuristic.
            let fresh = isNewInstall ?? !defaults.dictionaryRepresentation().keys.contains {
                $0.hasPrefix("flutter.")
            }
            first = fresh ? openedAt : Date.distantPast
            defaults.set(first, forKey: Key.first)
        }
        if openedAt.timeIntervalSince(first) >= 172800 {
            defaults.removeObject(forKey: Key.mask)
            defaults.removeObject(forKey: Key.sent)
            defaults.set(Date.distantPast, forKey: Key.first)
        }
    }

    private var age: TimeInterval { now().timeIntervalSince(first) }
    private var active: Bool { granted && lastForeground != nil && (0..<172800).contains(age) }

    func consent(_ allow: Bool) {
        guard allow else {
            if granted || defaults.object(forKey: Key.mask) != nil || defaults.object(forKey: Key.sent) != nil {
                generation += 1
                defaults.removeObject(forKey: Key.mask)
                defaults.removeObject(forKey: Key.sent)
                // Never combine a second account with this installation.
                defaults.set(Date.distantPast, forKey: Key.first)
            }
            granted = false
            return
        }
        guard defaults.object(forKey: Key.first) as? Date == first else { return }
        guard !granted else { return }
        granted = true
        submitVisibleSession()
    }

    func foreground() {
        lastForeground = now()
        submitVisibleSession()
    }

    private func submitVisibleSession() {
        guard active else { return }
        if let visible = lastForeground, visible.timeIntervalSince(first) >= 86400,
           enabled.contains(.returnDayOne) {
            record(.returnDayOne)
        } else {
            flush()
        }
    }

    func record(_ event: QualityEvent) {
        guard active, enabled.contains(event) else { return }
        if event == .onboarding && age >= 86400 { return }
        if event == .returnDayOne && age < 86400 { return }
        defaults.set(defaults.integer(forKey: Key.mask) | event.bit, forKey: Key.mask)
        flush()
    }

    private func flush() {
        guard active, !inFlight else { return }
        let mask = defaults.integer(forKey: Key.mask)
        guard QualityValue.codes.indices.contains(mask) else { return }
        let value = QualityValue(mask: mask)
        let sent = defaults.object(forKey: Key.sent) as? Int ?? -1
        guard value.fine > sent else { return }
        let current = generation
        inFlight = true
        submit(value) { [weak self] success in
            guard let self = self else { return }
            self.inFlight = false
            guard current == self.generation, self.active else { return }
            if success { self.defaults.set(value.fine, forKey: Key.sent) }
            if self.defaults.integer(forKey: Key.mask) != mask { self.flush() }
        }
    }
}

#if os(iOS) && !targetEnvironment(macCatalyst)
@available(iOS 16.1, *)
extension InstallTallyQuality {
    convenience init(enabled: Set<QualityEvent>, isNewInstall: Bool? = nil) {
        self.init(defaults: .standard, enabled: enabled, isNewInstall: isNewInstall, now: Date.init) { value, done in
            let coarse: SKAdNetwork.CoarseConversionValue
            switch value.coarse {
            case 2: coarse = .high
            case 1: coarse = .medium
            default: coarse = .low
            }
            // StoreKit mirrors these updates to AdAttributionKit on supported OS versions.
            SKAdNetwork.updatePostbackConversionValue(value.fine, coarseValue: coarse, lockWindow: false) { error in
                DispatchQueue.main.async { done(error == nil) }
            }
        }
    }

    #if canImport(Flutter)
    func bind(to messenger: FlutterBinaryMessenger) {
        let channel = FlutterMethodChannel(name: "installtally/quality-v1", binaryMessenger: messenger)
        channel.setMethodCallHandler { [weak self] call, result in
            switch call.method {
            case "allow": self?.consent(true)
            case "deny": self?.consent(false)
            case "foreground": self?.foreground()
            case "onboarding": self?.record(.onboarding)
            case "trial": self?.record(.trial)
            case "paid": self?.record(.paid)
            default: result(FlutterMethodNotImplemented); return
            }
            result(nil)
        }
    }
    #endif
}
#endif
