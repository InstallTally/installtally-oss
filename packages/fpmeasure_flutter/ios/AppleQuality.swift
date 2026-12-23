// SPDX-License-Identifier: Apache-2.0
#if os(iOS) && !targetEnvironment(macCatalyst)
/// One instance per app. Create only after applying your app's measurement policy.
@available(iOS 16.1, *)
@MainActor
public final class AppleQuality {
    private let writer: InstallTallyQuality

    /// Pass your existing first-run flag, captured before marking setup complete.
    /// A saved v1 start survives process restarts. Upgrades without a start stay silent.
    public init(enabled: Set<QualityEvent>, isNewInstall: Bool) {
        writer = InstallTallyQuality(enabled: enabled, isNewInstall: isNewInstall)
        writer.consent(true)
    }

    /// Call on the first visible session and each real return from the background.
    public func foreground() {
        writer.foreground()
    }

    /// A day-one return is calculated by foreground() alone.
    public func record(_ event: QualityEvent) {
        guard event != .returnDayOne else { return }
        writer.record(event)
    }

    /// Permanently end this installation's measurement, including across relaunch.
    public func stop() {
        writer.consent(false)
    }
}
#endif
