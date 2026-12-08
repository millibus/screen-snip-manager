import AppKit
import Carbon
import XCTest
@testable import ClipboardManager

final class ClipboardLifecycleTests: XCTestCase {
    private var store: ClipboardStore!
    private var directory: URL!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        store = ClipboardStore(dbPath: directory.appendingPathComponent("clipboard.sqlite").path)
    }

    override func tearDownWithError() throws {
        store = nil
        try FileManager.default.removeItem(at: directory)
    }

    func testPasteboardWatcherSkipsConcealedAndTransientCopies() {
        let pasteboard = NSPasteboard.withUniqueName()
        defer { pasteboard.releaseGlobally() }
        let queue = DispatchQueue(label: "ClipboardLifecycleTests.pasteboard")
        let watcher = PasteboardWatcher(pasteboard: pasteboard, store: store, workQueue: queue)

        for marker in ["org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType"] {
            let item = NSPasteboardItem()
            item.setString("short password", forType: .string)
            item.setData(Data(), forType: NSPasteboard.PasteboardType(marker))
            pasteboard.clearContents()
            XCTAssertTrue(pasteboard.writeObjects([item]))

            watcher.checkPasteboard()
            watcher.checkPasteboard()
            queue.sync {}
            XCTAssertTrue(store.fetchEntries().isEmpty, marker)
        }

        pasteboard.clearContents()
        XCTAssertTrue(pasteboard.setString("ordinary clipboard text", forType: .string))
        watcher.checkPasteboard()
        queue.sync {}
        XCTAssertEqual(store.fetchEntries().compactMap(\.textContent), ["ordinary clipboard text"])
    }

    func testPasteboardWatcherDoesNotReprocessChangeBeforeMainQueueCanRun() throws {
        let pasteboard = NSPasteboard.withUniqueName()
        defer { pasteboard.releaseGlobally() }
        let queue = DispatchQueue(label: "ClipboardLifecycleTests.pasteboard")
        let watcher = PasteboardWatcher(pasteboard: pasteboard, store: store, workQueue: queue)
        pasteboard.clearContents()
        XCTAssertTrue(pasteboard.setString("first clipboard text", forType: .string))

        queue.suspend()
        watcher.checkPasteboard()
        watcher.checkPasteboard()
        queue.resume()
        queue.sync {}
        let firstCopy = try XCTUnwrap(store.fetchEntries().first)

        watcher.checkPasteboard()
        queue.sync {}
        let afterRepeatedPoll = try XCTUnwrap(store.fetchEntries().first)
        XCTAssertEqual(afterRepeatedPoll.createdAt, firstCopy.createdAt)

        pasteboard.clearContents()
        XCTAssertTrue(pasteboard.setString("second clipboard text", forType: .string))
        watcher.checkPasteboard()
        queue.sync {}
        XCTAssertEqual(store.fetchEntries().compactMap(\.textContent), ["second clipboard text", "first clipboard text"])
    }

    @MainActor
    func testExpiryCleanupDeletesExpiredRowsAtLaunchAndTermination() throws {
        let delegate = AppDelegate()
        let beforeLaunch = try insertSensitiveFixture(hash: "before-launch", expiresAt: Date().addingTimeInterval(-60))
        let stillCurrent = try insertSensitiveFixture(hash: "current", expiresAt: Date().addingTimeInterval(60))
        XCTAssertNotNil(store.fetchImageData(for: beforeLaunch))

        delegate.startExpiryCleanup(for: store)
        XCTAssertNil(store.fetchImageData(for: beforeLaunch))
        XCTAssertNotNil(store.fetchImageData(for: stillCurrent))

        let beforeQuit = try insertSensitiveFixture(hash: "before-quit", expiresAt: Date().addingTimeInterval(-60))
        XCTAssertNotNil(store.fetchImageData(for: beforeQuit))
        delegate.applicationWillTerminate(Notification(name: NSApplication.willTerminateNotification))
        XCTAssertNil(store.fetchImageData(for: beforeQuit))
        XCTAssertNotNil(store.fetchImageData(for: stillCurrent))
    }

    @MainActor
    func testExpiryCleanupPurgesWhileRunning() throws {
        let delegate = AppDelegate()
        delegate.startExpiryCleanup(for: store)
        defer { delegate.applicationWillTerminate(Notification(name: NSApplication.willTerminateNotification)) }
        let id = try insertSensitiveFixture(hash: "during-run", expiresAt: Date().addingTimeInterval(-1))
        XCTAssertNotNil(store.fetchImageData(for: id))

        let purged = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            self.store.fetchImageData(for: id) == nil
        }, object: nil)
        wait(for: [purged], timeout: 9)
    }

    // fetchImageData can see expired rows, unlike the history queries.
    private func insertSensitiveFixture(hash: String, expiresAt: Date) throws -> Int64 {
        store.insertEntry(contentType: .image, textContent: "Image", imageData: Data([0x01]), hash: hash,
                          expiresAt: Date().addingTimeInterval(60), isSensitive: true)
        let entry = try XCTUnwrap(store.fetchEntries().first { $0.hash == hash })
        store.insertEntry(contentType: .image, textContent: "Image", imageData: Data([0x01]), hash: hash,
                          expiresAt: expiresAt, isSensitive: true)
        return entry.id
    }
}

final class HotkeyRecordingTests: XCTestCase {
    private let suite = "HotkeyRecordingTests." + UUID().uuidString
    private lazy var defaults = UserDefaults(suiteName: suite)!
    private let notifications = NotificationCenter()

    override func setUp() {
        super.setUp()
        defaults.set(kVK_ANSI_V, forKey: UserDefaultsKeys.hotkeyKeyCode)
        defaults.set(cmdKey, forKey: UserDefaultsKeys.hotkeyModifiers)
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suite)
        super.tearDown()
    }

    @MainActor
    func testBareAndShiftOnlyKeysLeaveShortcutAndRecordingIntact() {
        let ended = XCTNSNotificationExpectation(name: .hotkeyRecordingEnded, object: nil, notificationCenter: notifications)
        ended.isInverted = true

        record(kVK_ANSI_A, flags: [])
        record(kVK_ANSI_A, flags: [.shift, .capsLock])

        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyKeyCode), kVK_ANSI_V)
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyModifiers), cmdKey)
        wait(for: [ended], timeout: 0.1)
    }

    @MainActor
    func testEscapeCancelsWithoutChangingShortcutEvenWithModifiers() {
        let ended = XCTNSNotificationExpectation(name: .hotkeyRecordingEnded, object: nil, notificationCenter: notifications)
        let changed = XCTNSNotificationExpectation(name: .hotkeyDidChange, object: nil, notificationCenter: notifications)
        changed.isInverted = true

        record(kVK_Escape, flags: .command)

        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyKeyCode), kVK_ANSI_V)
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyModifiers), cmdKey)
        wait(for: [ended, changed], timeout: 0.1)
    }

    @MainActor
    func testRecordingKeepsShortcutModifiersAndIgnoresCapsLock() {
        let changed = XCTNSNotificationExpectation(name: .hotkeyDidChange, object: nil, notificationCenter: notifications)

        record(kVK_ANSI_A, flags: [.command, .shift, .capsLock])
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyKeyCode), kVK_ANSI_A)
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyModifiers), cmdKey | shiftKey)
        wait(for: [changed], timeout: 1)

        record(kVK_ANSI_B, flags: .option)
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyModifiers), optionKey)
        record(kVK_ANSI_C, flags: .control)
        XCTAssertEqual(defaults.integer(forKey: UserDefaultsKeys.hotkeyModifiers), controlKey)
    }

    @MainActor
    private func record(_ keyCode: Int, flags: NSEvent.ModifierFlags) {
        PreferencesView.handleHotkeyRecording(keyCode: UInt16(keyCode), flags: flags,
                                              defaults: defaults, notifications: notifications)
    }
}
