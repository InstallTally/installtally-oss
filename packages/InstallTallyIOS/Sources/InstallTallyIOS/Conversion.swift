#if os(iOS) && !targetEnvironment(macCatalyst)
import AdAttributionKit
import StoreKit
#endif

/// App-defined conversion state. Apple may share values with the winning ad network.
public struct Conversion: Sendable {
    public enum Coarse: String, Sendable {
        case low, medium, high
    }

    public let fine: Int
    public let coarse: Coarse

    public init?(fine: Int, coarse: Coarse) {
        guard (0...63).contains(fine) else { return nil }
        self.fine = fine
        self.coarse = coarse
    }

    public static let firstLaunch = Conversion(fine: 0, coarse: .low)!

    #if os(iOS) && !targetEnvironment(macCatalyst)
    /// Call explicitly. The host app owns the mapping and update cadence.
    public func submit() async throws {
        if #available(iOS 17.4, *) {
            let value: AdAttributionKit.CoarseConversionValue
            switch coarse {
            case .low: value = .low
            case .medium: value = .medium
            case .high: value = .high
            }
            try await Postback.updateConversionValue(fine, coarseConversionValue: value, lockPostback: false)
        } else {
            let value: SKAdNetwork.CoarseConversionValue
            switch coarse {
            case .low: value = .low
            case .medium: value = .medium
            case .high: value = .high
            }
            try await SKAdNetwork.updatePostbackConversionValue(fine, coarseValue: value, lockWindow: false)
        }
    }
    #endif
}
