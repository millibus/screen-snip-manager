import XCTest
@testable import ClipboardManager

final class ClipboardStoreTests: XCTestCase {

    private var store: ClipboardStore!
    private var tempDir: URL!
    private var defaults: UserDefaults!
    private var defaultsSuite: String!

    override func setUp() {
        super.setUp()
        tempDir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defaultsSuite = "ClipboardStoreTests." + UUID().uuidString
        defaults = UserDefaults(suiteName: defaultsSuite)!
        store = ClipboardStore(dbPath: tempDir.appendingPathComponent("test.sqlite").path, defaults: defaults)
    }

    override func tearDown() {
        store = nil
        defaults.removePersistentDomain(forName: defaultsSuite)
        try? FileManager.default.removeItem(at: tempDir)
        super.tearDown()
    }

    func testDedupeRefreshesExpiryAndPreservesSensitivity() {
        let hash = "abc123"
        let expiresOld = Date().addingTimeInterval(10)
        store.insertEntry(contentType: .text, textContent: "first", imageData: nil, hash: hash, expiresAt: expiresOld, isSensitive: true)

        var entries = store.fetchEntries(limit: 10)
        XCTAssertEqual(entries.count, 1)
        XCTAssertNotNil(entries[0].expiresAt)
        XCTAssertEqual(entries[0].expiresAt!.timeIntervalSince1970, expiresOld.timeIntervalSince1970, accuracy: 1)
        XCTAssertTrue(entries[0].isSensitive)

        let expiresNew = Date().addingTimeInterval(300)
        store.insertEntry(contentType: .text, textContent: "first", imageData: nil, hash: hash, expiresAt: expiresNew, isSensitive: false)

        entries = store.fetchEntries(limit: 10)
        XCTAssertEqual(entries.count, 1)
        XCTAssertNotNil(entries[0].expiresAt)
        XCTAssertEqual(entries[0].expiresAt!.timeIntervalSince1970, expiresNew.timeIntervalSince1970, accuracy: 1)
        XCTAssertTrue(entries[0].isSensitive)
    }

    func testDedupePreservesPinnedExpiry() throws {
        let existingExpiry = Date().addingTimeInterval(120)
        for (hash, expiry) in [("no-expiry", nil), ("with-expiry", existingExpiry)] {
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash, expiresAt: expiry)
            let entry = try XCTUnwrap(store.fetchEntries().first { $0.hash == hash })
            store.setPinned(entryId: entry.id, pinned: true)
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash,
                              expiresAt: Date().addingTimeInterval(10), isSensitive: true)

            let updated = try XCTUnwrap(store.fetchEntries().first { $0.id == entry.id })
            XCTAssertTrue(updated.isPinned)
            XCTAssertTrue(updated.isSensitive)
            XCTAssertEqual(updated.expiresAt, entry.expiresAt)
        }
    }

    func testDedupeWithoutNewExpiryRetainsExistingExpiry() throws {
        let expiry = Date().addingTimeInterval(120)
        store.insertEntry(contentType: .text, textContent: "secret", imageData: nil, hash: "secret",
                          expiresAt: expiry, isSensitive: true)
        let original = try XCTUnwrap(store.fetchEntries().first)
        store.insertEntry(contentType: .text, textContent: "secret", imageData: nil, hash: "secret")

        let entry = try XCTUnwrap(store.fetchEntries().first)
        XCTAssertEqual(entry.expiresAt, original.expiresAt)
        XCTAssertTrue(entry.isSensitive)
    }

    func testSearchTreatsLikeWildcardsAndEscapeCharacterLiterally() {
        for value in ["level 50%", "file_name", "path\\file", "mixed\\%_end", "ordinary text"] {
            store.insertEntry(contentType: .text, textContent: value, imageData: nil, hash: value)
        }

        XCTAssertEqual(Set(store.entries(matching: "%").compactMap(\.textContent)), ["level 50%", "mixed\\%_end"])
        XCTAssertEqual(Set(store.entries(matching: "_").compactMap(\.textContent)), ["file_name", "mixed\\%_end"])
        XCTAssertEqual(Set(store.entries(matching: "\\").compactMap(\.textContent)), ["path\\file", "mixed\\%_end"])
        XCTAssertEqual(store.entries(matching: "\\%_").compactMap(\.textContent), ["mixed\\%_end"])
    }

    func testPinnedEntriesDoNotConsumeUnpinnedHistorySlots() throws {
        defaults.set(1, forKey: UserDefaultsKeys.maxHistory)
        for hash in ["pin-a", "pin-b"] {
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash)
            let entry = try XCTUnwrap(store.fetchEntries().first { $0.hash == hash })
            store.setPinned(entryId: entry.id, pinned: true)
        }
        for hash in ["old-unpinned", "new-unpinned"] {
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash)
        }

        let hashes = Set(store.fetchEntries().map(\.hash))
        XCTAssertEqual(hashes, ["pin-a", "pin-b", "new-unpinned"])
    }

    func testOverlayFetchAppliesLowerHistoryLimitWithoutConsumingPinSlots() throws {
        defaults.set(3, forKey: UserDefaultsKeys.maxHistory)
        for hash in ["pin-a", "pin-b"] {
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash)
            let entry = try XCTUnwrap(store.fetchEntries().first { $0.hash == hash })
            store.setPinned(entryId: entry.id, pinned: true)
        }
        for hash in ["old-unpinned", "new-unpinned"] {
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash)
        }
        store.insertEntry(contentType: .text, textContent: "expired", imageData: nil, hash: "expired",
                          expiresAt: Date().addingTimeInterval(-60))

        XCTAssertEqual(store.fetchOverlayEntries().filter { !$0.isPinned }.map(\.hash), ["new-unpinned", "old-unpinned"])

        for limit in [1, 0] {
            defaults.set(limit, forKey: UserDefaultsKeys.maxHistory)
            let entries = store.fetchOverlayEntries()
            XCTAssertEqual(Set(entries.filter(\.isPinned).map(\.hash)), ["pin-a", "pin-b"])
            XCTAssertEqual(entries.filter { !$0.isPinned }.map(\.hash), ["new-unpinned"])
        }
        XCTAssertEqual(store.fetchEntries().count, 4)
    }

    func testNonpositiveHistoryLimitKeepsNewestUnpinnedEntry() {
        for (limit, hash) in [(0, "zero"), (-1, "negative")] {
            defaults.set(limit, forKey: UserDefaultsKeys.maxHistory)
            store.insertEntry(contentType: .text, textContent: hash, imageData: nil, hash: hash)

            XCTAssertEqual(store.fetchEntries().map(\.hash), [hash])
        }
    }

    func testExpiredEntriesExcludedFromFetch() {
        let hash = "expireme"
        let past = Date().addingTimeInterval(-60)
        store.insertEntry(contentType: .text, textContent: "gone", imageData: nil, hash: hash, expiresAt: past, isSensitive: false)

        let entries = store.fetchEntries(limit: 10)
        XCTAssertEqual(entries.count, 0)
    }

    func testPinnedEntryRetained() {
        store.insertEntry(contentType: .text, textContent: "pinned", imageData: nil, hash: "pin1")
        let entries = store.fetchEntries(limit: 10)
        XCTAssertEqual(entries.count, 1)
        store.setPinned(entryId: entries[0].id, pinned: true)
        let after = store.fetchEntries(limit: 10)
        XCTAssertTrue(after[0].isPinned)
    }
}
