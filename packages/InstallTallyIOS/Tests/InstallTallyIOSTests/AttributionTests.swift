import XCTest
@testable import InstallTallyIOS

final class AttributionTests: XCTestCase {
    func testAppleRangeAndAppSpecificMapping() {
        XCTAssertNil(Conversion(fine: -1, coarse: .low))
        XCTAssertNil(Conversion(fine: 64, coarse: .high))
        XCTAssertEqual(Conversion(fine: 63, coarse: .high)?.fine, 63)
        XCTAssertEqual(Conversion.firstLaunch.fine, 0)
        XCTAssertEqual(Conversion.firstLaunch.coarse, .low)
    }
}
