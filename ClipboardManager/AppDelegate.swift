import AppKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var menuBarController: MenuBarController?
    private var hotKeyService: HotKeyService?
    private var pasteboardWatcher: PasteboardWatcher?
    private var expiryCleanupTimer: Timer?
    private var expiryCleanupStore: ClipboardStore?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Hosted unit tests supply their own pasteboards and stores.
        guard NSClassFromString("XCTestCase") == nil else { return }
        registerDefaultPreferences()

        // Single instance: if another instance is already running, activate it and quit this launch
        if let bundleId = Bundle.main.bundleIdentifier {
            let running = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId)
            let others = running.filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
            if let existing = others.first {
                existing.activate(options: [])
                NSApp.terminate(nil)
                return
            }
        }

        startExpiryCleanup(for: .shared)
        pasteboardWatcher = PasteboardWatcher()
        pasteboardWatcher?.start()
        menuBarController = MenuBarController()
        menuBarController?.setup()

        hotKeyService = HotKeyService()
        hotKeyService?.onHotKey = { [weak self] in
            self?.menuBarController?.toggleOverlay()
        }
        hotKeyService?.register()

        NotificationCenter.default.addObserver(
            self,
            selector: #selector(AppDelegate.hotkeyDidChange),
            name: .hotkeyDidChange,
            object: nil
        )

        NSApp.setActivationPolicy(.accessory)
    }

    func startExpiryCleanup(for store: ClipboardStore) {
        expiryCleanupTimer?.invalidate()
        expiryCleanupStore = store
        store.deleteExpiredEntries()
        let timer = Timer(timeInterval: 5, repeats: true) { _ in
            store.deleteExpiredEntries()
        }
        timer.tolerance = 0.5
        RunLoop.main.add(timer, forMode: .common)
        expiryCleanupTimer = timer
    }

    func applicationWillTerminate(_ notification: Notification) {
        pasteboardWatcher = nil
        expiryCleanupTimer?.invalidate()
        expiryCleanupTimer = nil
        expiryCleanupStore?.deleteExpiredEntries()
        expiryCleanupStore = nil
        hotKeyService?.unregister()
    }

    private func registerDefaultPreferences() {
        UserDefaults.standard.register(defaults: [
            UserDefaultsKeys.hotkeyModifiers: UserDefaultsKeys.hotkeyModifiersDefault,
            UserDefaultsKeys.hotkeyKeyCode: Int(UserDefaultsKeys.hotkeyKeyCodeDefault),
            UserDefaultsKeys.maxHistory: UserDefaultsKeys.maxHistoryDefault,
            UserDefaultsKeys.autoPasteOnSelect: UserDefaultsKeys.autoPasteOnSelectDefault,
            UserDefaultsKeys.storeSensitiveData: UserDefaultsKeys.storeSensitiveDataDefault,
            UserDefaultsKeys.sensitiveExpirySeconds: UserDefaultsKeys.sensitiveExpirySecondsDefault,
        ])
        // Generate UI Code (Gemini) was removed; drop any API key earlier builds saved in plain-text preferences.
        UserDefaults.standard.removeObject(forKey: "geminiAPIKey")
    }

    @objc private func hotkeyDidChange() {
        hotKeyService?.reregister()
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls where url.scheme?.lowercased() == "clipboardmanager" {
            if url.host == nil || url.host == "show" || url.path == "/show" || url.path == "" {
                menuBarController?.showOverlay()
                break
            }
        }
    }
}
