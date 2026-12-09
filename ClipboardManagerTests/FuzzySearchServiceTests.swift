import XCTest
@testable import ClipboardManager

final class FuzzySearchServiceTests: XCTestCase {
    private func makeTextEntry(id: Int64, text: String) -> ClipboardEntry {
        ClipboardEntry(
            id: id,
            contentType: .text,
            textContent: text,
            imageData: nil,
            hash: "h\(id)",
            createdAt: Date(),
            expiresAt: nil,
            isPinned: false,
            isSensitive: false,
            tags: nil
        )
    }

    func testSearchFindsTextBeyondPreview() {
        let entry = makeTextEntry(id: 1, text: String(repeating: "a", count: 100) + "needle")

        XCTAssertEqual(FuzzySearchService.shared.search([entry], query: "needle").map(\.id), [1])
    }

    func testOverlaySelectsBestMatchWhenQueryChangesAndKeepsManualSelectionOnRefresh() {
        var strongerMatch = makeTextEntry(id: 1, text: "abc")
        strongerMatch.createdAt = Date(timeIntervalSince1970: 1)
        var weakerMatch = makeTextEntry(id: 2, text: "a..b..c")
        weakerMatch.createdAt = Date(timeIntervalSince1970: 2)
        let candidates = [weakerMatch, strongerMatch]
        var results = SearchOverlayView.Results()

        results.refresh(from: candidates, query: "")
        XCTAssertEqual(results.selectedId, weakerMatch.id)

        results.refresh(from: candidates, query: "abc")
        XCTAssertEqual(results.entries.map(\.id), [strongerMatch.id, weakerMatch.id])
        XCTAssertEqual(results.selectedId, strongerMatch.id)

        results.moveSelection(by: 1)
        XCTAssertEqual(results.selectedId, weakerMatch.id)
        results.refresh(from: candidates, query: "abc")
        XCTAssertEqual(results.selectedId, weakerMatch.id)

        results.refresh(from: candidates, query: "no matches")
        XCTAssertNil(results.selectedId)
    }

    func testOverlayPreservesFuzzyRankWithinPinnedAndUnpinnedGroups() {
        var olderPinned = makeTextEntry(id: 1, text: "abc")
        olderPinned.createdAt = Date(timeIntervalSince1970: 1)
        olderPinned.isPinned = true
        olderPinned.tags = "work"
        var newerPinned = makeTextEntry(id: 2, text: "a..b..c")
        newerPinned.createdAt = Date(timeIntervalSince1970: 2)
        newerPinned.isPinned = true
        newerPinned.tags = "work"
        var olderUnpinned = makeTextEntry(id: 3, text: "abc")
        olderUnpinned.createdAt = Date(timeIntervalSince1970: 1)
        olderUnpinned.tags = "work"
        var newerUnpinned = makeTextEntry(id: 4, text: "a..b..c")
        newerUnpinned.createdAt = Date(timeIntervalSince1970: 2)
        newerUnpinned.tags = "work"
        let entries = [newerPinned, olderPinned, newerUnpinned, olderUnpinned, makeTextEntry(id: 5, text: "abc")]

        XCTAssertEqual(SearchOverlayView.matchingEntries(in: entries, query: "tag:work abc").map(\.id), [1, 2, 3, 4])
        XCTAssertEqual(SearchOverlayView.matchingEntries(in: entries, query: "tag:work").map(\.id), [2, 1, 4, 3])
    }

    func testSearchReturnsOriginalOrderForEmptyQuery() {
        let entries = [
            makeTextEntry(id: 1, text: "alpha"),
            makeTextEntry(id: 2, text: "beta"),
            makeTextEntry(id: 3, text: "gamma")
        ]

        let result = FuzzySearchService.shared.search(entries, query: "   ")

        XCTAssertEqual(result.map(\.id), entries.map(\.id))
    }

    func testSearchFindsFuzzyMatchesInScoreOrder() {
        let entries = [
            makeTextEntry(id: 1, text: "abc"),
            makeTextEntry(id: 2, text: "aXbYc"),
            makeTextEntry(id: 3, text: "a b c")
        ]

        let result = FuzzySearchService.shared.search(entries, query: "abc")

        XCTAssertEqual(result.map(\.id), [1, 3, 2], "Consecutive and word-boundary matches should rank higher")
    }

    func testSearchExcludesEntriesThatDoNotMatchPatternOrder() {
        let entries = [
            makeTextEntry(id: 1, text: "clipboard"),
            makeTextEntry(id: 2, text: "history"),
            makeTextEntry(id: 3, text: "boardclip")
        ]

        let result = FuzzySearchService.shared.search(entries, query: "cbd")

        XCTAssertEqual(result.map(\.id), [1], "Only entries with query characters in order should be returned")
    }
}
