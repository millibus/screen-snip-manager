import AppKit
import CryptoKit
import Foundation

final class PasteboardWatcher {
    private var timer: Timer?
    private var lastChangeCount: Int
    private let interval: TimeInterval = 0.5
    private static let privateTypes: Set<NSPasteboard.PasteboardType> = [
        NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"),
        NSPasteboard.PasteboardType("org.nspasteboard.TransientType"),
    ]
    private let pasteboard: NSPasteboard
    private let store: ClipboardStore
    private let workQueue: DispatchQueue

    init(pasteboard: NSPasteboard = .general, store: ClipboardStore = .shared,
         workQueue: DispatchQueue = DispatchQueue(label: "ClipboardManager.PasteboardWatcher", qos: .utility)) {
        self.pasteboard = pasteboard
        self.store = store
        self.workQueue = workQueue
        lastChangeCount = pasteboard.changeCount
    }

    func start() {
        guard timer == nil else { return }
        timer = Timer(timeInterval: interval, repeats: true) { [weak self] _ in
            self?.checkPasteboard()
        }
        if let timer {
            RunLoop.main.add(timer, forMode: .common)
        }
    }

    deinit {
        timer?.invalidate()
    }

    func checkPasteboard() {
        let current = pasteboard.changeCount
        guard current != lastChangeCount else { return }
        lastChangeCount = current
        if let types = pasteboard.types, !Self.privateTypes.isDisjoint(with: types) { return }

        let string = pasteboard.string(forType: .string)
        let pngData = pasteboard.data(forType: .png)
        let tiffData = pasteboard.data(forType: .tiff)
        // Discard the snapshot if a new copy arrived while reading its types or data.
        guard pasteboard.changeCount == current else { return }

        workQueue.async { [weak self] in
            guard let self = self else { return }

            if let string = string {
                let hash = Self.sha256(string)
                let storeSensitive = UserDefaults.standard.object(forKey: UserDefaultsKeys.storeSensitiveData) as? Bool ?? UserDefaultsKeys.storeSensitiveDataDefault
                let expirySecs = UserDefaults.standard.object(forKey: UserDefaultsKeys.sensitiveExpirySeconds) as? Int ?? UserDefaultsKeys.sensitiveExpirySecondsDefault
                
                if SensitiveDataDetector.shared.isSensitive(string) {
                    if storeSensitive {
                        let expiresAt = Date().addingTimeInterval(TimeInterval(expirySecs))
                        self.store.insertEntry(contentType: .text, textContent: string, imageData: nil, hash: hash, expiresAt: expiresAt, isSensitive: true)
                    }
                } else {
                    self.store.insertEntry(contentType: .text, textContent: string, imageData: nil, hash: hash)
                }
            } else {
                var imageData: Data? = pngData
                if imageData == nil, let tiff = tiffData, let img = NSImage(data: tiff),
                   let tiffRep = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiffRep) {
                    imageData = rep.representation(using: .png, properties: [:])
                }
                
                if let data = imageData {
                    let hash = Self.sha256(data)
                    self.store.insertEntry(contentType: .image, textContent: "Image", imageData: data, hash: hash)
                }
            }
        }
    }

    private static func sha256(_ data: Data) -> String {
        let hash = SHA256.hash(data: data)
        return hash.map { String(format: "%02x", $0) }.joined()
    }

    private static func sha256(_ string: String) -> String {
        sha256(Data(string.utf8))
    }
}
