import XCTest
import Foundation
@testable import LearningHarness

/// A 45-minute lecture compile is a single long server call (15 model-written segments,
/// ~51 s measured on this machine). The app used to send it on the default session, whose
/// `timeoutIntervalForResource` is 45 s. Passing a larger per-request `timeoutInterval`
/// did not help: that property bounds the gap *between* packets, not the total request.
/// The lecture therefore always died at 45 s with "请求超时", long before the model could
/// finish. These tests pin the budget that keeps a healthy compile from being aborted.
final class LectureTimeoutTests: XCTestCase {
    func testLongLivedSessionOutOflivesARealLectureCompile() {
        // The measured compile is ~51 s. Leave generous room for a slower Mac while keeping
        // a finite ceiling so a hung server cannot hold the theatre forever.
        XCTAssertGreaterThan(APISessionPolicy.longResource, 51,
                             "the long-wait session must outlast a real lecture compile")
        XCTAssertLessThanOrEqual(APISessionPolicy.longResource, 900,
                                 "a hung compile still needs a finite ceiling")
    }

    func testStandardSessionRemainsTightAndLongSessionIsDistinct() {
        XCTAssertEqual(APISessionPolicy.standardResource, 45)
        XCTAssertGreaterThan(APISessionPolicy.longResource, APISessionPolicy.standardResource)

        let standard = APISessionPolicy.configuration(
            request: APISessionPolicy.standardRequest, resource: APISessionPolicy.standardResource)
        let long = APISessionPolicy.configuration(
            request: APISessionPolicy.longRequest, resource: APISessionPolicy.longResource)
        XCTAssertEqual(standard.timeoutIntervalForResource, 45)
        XCTAssertEqual(long.timeoutIntervalForResource, APISessionPolicy.longResource)
        XCTAssertEqual(long.timeoutIntervalForRequest, APISessionPolicy.longRequest)
    }
}
