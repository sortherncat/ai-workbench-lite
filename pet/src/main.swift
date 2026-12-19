import AppKit
import Foundation

private let dashboardURL = URL(
    string: ProcessInfo.processInfo.environment["WORKBENCH_API_BASE"] ?? "http://127.0.0.1:8765"
)!

private let inkColor = NSColor(srgbRed: 0.95, green: 0.96, blue: 0.99, alpha: 1)
private let mutedColor = NSColor(srgbRed: 0.65, green: 0.69, blue: 0.78, alpha: 1)
private let darkSurfaceColor = NSColor(srgbRed: 0.09, green: 0.11, blue: 0.15, alpha: 0.96)
private let darkCardColor = NSColor(srgbRed: 0.14, green: 0.16, blue: 0.22, alpha: 0.95)

private enum PetMood: String, CaseIterable {
    case idle, working, alert

    var title: String {
        switch self {
        case .idle: return "待机"
        case .working: return "工作中"
        case .alert: return "需关注"
        }
    }

    var tint: NSColor {
        switch self {
        case .idle: return NSColor(srgbRed: 0.22, green: 0.88, blue: 0.68, alpha: 1)
        case .working: return NSColor(srgbRed: 0.35, green: 0.65, blue: 1.0, alpha: 1)
        case .alert: return NSColor(srgbRed: 0.98, green: 0.45, blue: 0.38, alpha: 1)
        }
    }
}

private typealias JSON = [String: Any]

private func hexColor(_ hex: String?) -> NSColor? {
    guard let raw = hex?.trimmingCharacters(in: CharacterSet.whitespacesAndNewlines) else { return nil }
    let clean = raw.hasPrefix("#") ? String(raw.dropFirst()) : raw
    guard clean.count == 6, let value = UInt64(clean, radix: 16) else { return nil }
    let r = CGFloat((value >> 16) & 0xFF) / 255.0
    let g = CGFloat((value >> 8) & 0xFF) / 255.0
    let b = CGFloat(value & 0xFF) / 255.0
    return NSColor(srgbRed: r, green: g, blue: b, alpha: 1)
}

// MARK: - Skin Discovery (compatible with skin.json & pet.json)

private struct SpriteAnimConfig {
    let frames: Int
    let fps: Double
}

private struct PetSkin {
    let id: String
    let name: String
    let directory: URL
    let displaySize: NSSize
    let accentColor: NSColor
    let spriteURLs: [PetMood: URL]
    let animations: [PetMood: SpriteAnimConfig]

    static func candidateSkinRoots() -> [URL] {
        let fm = FileManager.default
        var roots: [URL] = []

        if let env = ProcessInfo.processInfo.environment["WORKBENCH_SKINS_DIR"], !env.isEmpty {
            roots.append(URL(fileURLWithPath: (env as NSString).expandingTildeInPath, isDirectory: true))
        }

        // Adjacent to the .app bundle (e.g. pet/WorkbenchPet.app -> pet/skins/)
        let bundleParent = Bundle.main.bundleURL.deletingLastPathComponent()
        roots.append(bundleParent.appendingPathComponent("skins", isDirectory: true))

        // Relative to current working directory
        let cwd = URL(fileURLWithPath: fm.currentDirectoryPath, isDirectory: true)
        roots.append(cwd.appendingPathComponent("pet/skins", isDirectory: true))
        roots.append(cwd.appendingPathComponent("skins", isDirectory: true))

        // Bundled inside WorkbenchPet.app/Contents/Resources/skins
        if let res = Bundle.main.resourceURL {
            roots.append(res.appendingPathComponent("skins", isDirectory: true))
        }

        // User Application Support skins folder
        if let appSupport = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first {
            roots.append(appSupport.appendingPathComponent("WorkbenchPet/skins", isDirectory: true))
        }

        var seen = Set<String>()
        return roots.filter { url in
            let path = url.standardizedFileURL.path
            guard !seen.contains(path) else { return false }
            seen.insert(path)
            var isDir: ObjCBool = false
            return fm.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
        }
    }

    static func discoverAll() -> [PetSkin] {
        let fm = FileManager.default
        var found: [PetSkin] = []
        var seenIds = Set<String>()

        for root in candidateSkinRoots() {
            guard let children = try? fm.contentsOfDirectory(
                at: root,
                includingPropertiesForKeys: [.isDirectoryKey],
                options: [.skipsHiddenFiles]
            ) else { continue }

            for dir in children.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
                var isDir: ObjCBool = false
                guard fm.fileExists(atPath: dir.path, isDirectory: &isDir), isDir.boolValue else { continue }
                guard let skin = load(from: dir, skinsRoot: root) else { continue }
                if !seenIds.contains(skin.id) {
                    seenIds.insert(skin.id)
                    found.append(skin)
                }
            }
        }

        return found
    }

    private static func readJSON(_ url: URL) -> JSON? {
        guard let data = try? Data(contentsOf: url),
              let obj = try? JSONSerialization.jsonObject(with: data) as? JSON else {
            return nil
        }
        return obj
    }

    private static func resolveSprite(path raw: String?, mood: PetMood, dir: URL, skinsRoot: URL) -> URL? {
        let fm = FileManager.default
        var candidates: [URL] = []
        if let raw, !raw.isEmpty {
            let expanded = (raw as NSString).expandingTildeInPath
            if expanded.hasPrefix("/") {
                candidates.append(URL(fileURLWithPath: expanded))
            } else {
                candidates.append(dir.appendingPathComponent(expanded))
                // Support repo-root-relative paths like "pet/skins/default/idle.png"
                let repoRoot = skinsRoot.deletingLastPathComponent().deletingLastPathComponent()
                candidates.append(repoRoot.appendingPathComponent(expanded))
                let petRoot = skinsRoot.deletingLastPathComponent()
                candidates.append(petRoot.appendingPathComponent(expanded))
            }
        }
        candidates.append(dir.appendingPathComponent("\(mood.rawValue).png"))
        return candidates.first { fm.isReadableFile(atPath: $0.path) }
    }

    static func load(from dir: URL, skinsRoot: URL) -> PetSkin? {
        let skinJSON = readJSON(dir.appendingPathComponent("skin.json"))
        let petJSON = readJSON(dir.appendingPathComponent("pet.json"))

        let hasAnySprite = PetMood.allCases.contains {
            FileManager.default.isReadableFile(atPath: dir.appendingPathComponent("\($0.rawValue).png").path)
        }
        if skinJSON == nil && petJSON == nil && !hasAnySprite {
            return nil
        }

        let folderId = dir.lastPathComponent
        let id = (skinJSON?["id"] as? String)
            ?? (petJSON?["id"] as? String)
            ?? folderId
        let name = (skinJSON?["name"] as? String)
            ?? (petJSON?["name"] as? String)
            ?? folderId.capitalized

        var size = NSSize(width: 140, height: 180)
        if let arr = (petJSON?["size"] as? [NSNumber]) ?? (skinJSON?["size"] as? [NSNumber]),
           arr.count >= 2 {
            let w = max(64, min(360, CGFloat(arr[0].doubleValue)))
            let h = max(64, min(420, CGFloat(arr[1].doubleValue)))
            size = NSSize(width: w, height: h)
        }

        let palette = skinJSON?["palette"] as? JSON
        let accent = hexColor(palette?["accent"] as? String)
            ?? NSColor(srgbRed: 0.49, green: 0.36, blue: 0.99, alpha: 1)

        let spritesDict = (skinJSON?["sprites"] as? JSON) ?? (petJSON?["sprites"] as? JSON) ?? [:]
        var resolvedSprites: [PetMood: URL] = [:]
        for mood in PetMood.allCases {
            if let url = resolveSprite(path: spritesDict[mood.rawValue] as? String, mood: mood, dir: dir, skinsRoot: skinsRoot) {
                resolvedSprites[mood] = url
            }
        }
        if resolvedSprites.isEmpty && skinJSON == nil && petJSON == nil {
            return nil
        }

        var anims: [PetMood: SpriteAnimConfig] = [:]
        if let rawAnims = (petJSON?["animations"] as? JSON) ?? (skinJSON?["animations"] as? JSON) {
            for mood in PetMood.allCases {
                if let cfg = rawAnims[mood.rawValue] as? JSON {
                    let frames = max(1, (cfg["frames"] as? NSNumber)?.intValue ?? 1)
                    let fps = max(1.0, (cfg["fps"] as? NSNumber)?.doubleValue ?? 8.0)
                    anims[mood] = SpriteAnimConfig(frames: frames, fps: fps)
                }
            }
        }

        return PetSkin(
            id: id,
            name: name,
            directory: dir,
            displaySize: size,
            accentColor: accent,
            spriteURLs: resolvedSprites,
            animations: anims
        )
    }
}

// MARK: - Quota Data Models & Client

private struct QuotaRow: Equatable {
    let id: String
    let label: String
    let percent: Double?
    let detail: String
    let resetAt: String?
}

private struct DeepSeekSummary: Equatable {
    let total: String?
    let granted: String?
    let toppedUp: String?
    let currencySymbol: String
    let error: String?
}

private struct QuotaSnapshot: Equatable {
    let mood: PetMood
    let runningTasks: Int
    let alert: Bool
    let deepSeek: DeepSeekSummary
    let rows: [QuotaRow]

    init(data: Data) throws {
        guard let root = try JSONSerialization.jsonObject(with: data) as? JSON else {
            throw NSError(domain: "Quota", code: 1)
        }
        let running = (root["running_tasks"] as? NSNumber)?.intValue ?? 0
        let isAlert = (root["alert"] as? NSNumber)?.boolValue ?? false
        runningTasks = max(0, running)
        alert = isAlert

        if let moodStr = root["pet_mood"] as? String, let parsed = PetMood(rawValue: moodStr) {
            mood = parsed
        } else if isAlert {
            mood = .alert
        } else if runningTasks > 0 {
            mood = .working
        } else {
            mood = .idle
        }

        let ds = root["deepseek"] as? JSON ?? [:]
        let balances = ds["balances"] as? [JSON] ?? []
        let primary = balances.first(where: { ($0["currency"] as? String) == "CNY" }) ?? balances.first
        let curr = (primary?["currency"] as? String ?? "CNY").uppercased()
        let sym = curr == "USD" ? "$" : "¥"
        deepSeek = DeepSeekSummary(
            total: primary?["total_balance"] as? String,
            granted: primary?["granted_balance"] as? String,
            toppedUp: primary?["topped_up_balance"] as? String,
            currencySymbol: sym,
            error: ds["error"] as? String
        )

        var parsedRows: [QuotaRow] = []
        if let rawRows = root["rows"] as? [JSON] {
            for item in rawRows {
                let id = (item["id"] as? String) ?? UUID().uuidString
                let label = (item["label"] as? String) ?? id
                let pctNum = (item["remaining_percent"] as? NSNumber)?.doubleValue
                let pct = pctNum.map { min(100.0, max(0.0, $0)) }
                let detail = (item["detail"] as? String)
                    ?? pct.map { String(format: "%.1f%%", $0) }
                    ?? "—"
                let resetAt = item["reset_at"] as? String
                parsedRows.append(QuotaRow(id: id, label: label, percent: pct, detail: detail, resetAt: resetAt))
            }
        }
        rows = parsedRows
    }
}

private final class QuotaClient: NSObject, URLSessionTaskDelegate {
    private lazy var session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [
            "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
            "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
            "ExceptionsList": ["127.0.0.1", "localhost"]
        ]
        cfg.urlCache = nil
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        cfg.timeoutIntervalForRequest = 6
        cfg.timeoutIntervalForResource = 10
        return URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
    }()

    func fetchQuota(forceRefresh: Bool, completion: @escaping (Result<QuotaSnapshot, Error>) -> Void) {
        let base = dashboardURL.appendingPathComponent("api/quota")
        let url: URL
        if forceRefresh, var comps = URLComponents(url: base, resolvingAgainstBaseURL: false) {
            comps.queryItems = [URLQueryItem(name: "refresh", value: "1")]
            url = comps.url ?? base
        } else {
            url = base
        }
        session.dataTask(with: url) { data, response, error in
            let result: Result<QuotaSnapshot, Error>
            if let error {
                result = .failure(error)
            } else if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                result = .failure(NSError(domain: "HTTP", code: http.statusCode))
            } else if let data {
                do {
                    result = .success(try QuotaSnapshot(data: data))
                } catch {
                    result = .failure(error)
                }
            } else {
                result = .failure(NSError(domain: "Quota", code: -1))
            }
            DispatchQueue.main.async { completion(result) }
        }.resume()
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }

    func stop() {
        session.invalidateAndCancel()
    }
}

// MARK: - Pet Stage View (Low-memory Sprite & Vector Fallback)

private final class PetStageView: NSView {
    private var mood: PetMood = .idle
    private var skin: PetSkin?
    private var currentImage: NSImage?
    private var animTimer: Timer?
    private var animFrame = 0
    private var totalFrames = 1

    var onSingleClick: (() -> Void)?
    var onDoubleClick: (() -> Void)?
    var onContextMenu: ((NSEvent) -> Void)?

    private var dragStartScreen: NSPoint = .zero
    private var windowStartOrigin: NSPoint = .zero
    private var didDrag = false

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
    }

    required init?(coder: NSCoder) {
        return nil
    }

    func configure(skin: PetSkin?, mood: PetMood) {
        let skinChanged = self.skin?.id != skin?.id
        let moodChanged = self.mood != mood
        self.skin = skin
        self.mood = mood
        if skinChanged || moodChanged || currentImage == nil {
            reloadSprite()
        }
        needsDisplay = true
    }

    private func reloadSprite() {
        animTimer?.invalidate()
        animTimer = nil
        animFrame = 0
        totalFrames = 1
        currentImage = nil

        guard let skin else { return }
        let url = skin.spriteURLs[mood] ?? skin.spriteURLs[.idle]
        guard let url, let image = NSImage(contentsOf: url) else { return }
        currentImage = image

        if let anim = skin.animations[mood], anim.frames > 1,
           image.size.width > image.size.height,
           image.size.width >= CGFloat(anim.frames) * 32 {
            totalFrames = anim.frames
            let interval = 1.0 / max(1.0, anim.fps)
            animTimer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in
                guard let self else { return }
                self.animFrame = (self.animFrame + 1) % self.totalFrames
                self.needsDisplay = true
            }
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        NSColor.clear.setFill()
        dirtyRect.fill()

        if let image = currentImage {
            let imgSize = image.size
            if totalFrames > 1 {
                let frameWidth = imgSize.width / CGFloat(totalFrames)
                let srcRect = NSRect(
                    x: CGFloat(animFrame) * frameWidth,
                    y: 0,
                    width: frameWidth,
                    height: imgSize.height
                )
                let dest = fittedRect(for: NSSize(width: frameWidth, height: imgSize.height), in: bounds.insetBy(dx: 4, dy: 4))
                image.draw(in: dest, from: srcRect, operation: .sourceOver, fraction: 1.0)
            } else {
                let dest = fittedRect(for: imgSize, in: bounds.insetBy(dx: 4, dy: 4))
                image.draw(in: dest, from: .zero, operation: .sourceOver, fraction: 1.0)
            }
            return
        }

        // Pure vector fallback when no PNG skin is loaded
        let accent = skin?.accentColor ?? mood.tint
        let circleRect = bounds.insetBy(dx: 24, dy: 24)
        let body = NSBezierPath(ovalIn: circleRect)
        NSColor(srgbRed: 0.13, green: 0.15, blue: 0.21, alpha: 0.94).setFill()
        body.fill()
        accent.setStroke()
        body.lineWidth = 3.0
        body.stroke()

        let eyeY = circleRect.midY + 6
        let eyeLeft = NSRect(x: circleRect.midX - 18, y: eyeY, width: 8, height: 10)
        let eyeRight = NSRect(x: circleRect.midX + 10, y: eyeY, width: 8, height: 10)
        mood.tint.setFill()
        NSBezierPath(ovalIn: eyeLeft).fill()
        NSBezierPath(ovalIn: eyeRight).fill()
    }

    private func fittedRect(for src: NSSize, in box: NSRect) -> NSRect {
        guard src.width > 0, src.height > 0 else { return box }
        let scale = min(box.width / src.width, box.height / src.height)
        let w = src.width * scale
        let h = src.height * scale
        return NSRect(x: box.midX - w / 2, y: box.minY, width: w, height: h)
    }

    override func mouseDown(with event: NSEvent) {
        dragStartScreen = NSEvent.mouseLocation
        windowStartOrigin = window?.frame.origin ?? .zero
        didDrag = false
    }

    override func mouseDragged(with event: NSEvent) {
        guard let window else { return }
        let current = NSEvent.mouseLocation
        let dx = current.x - dragStartScreen.x
        let dy = current.y - dragStartScreen.y
        if abs(dx) > 3 || abs(dy) > 3 {
            didDrag = true
        }
        window.setFrameOrigin(NSPoint(x: windowStartOrigin.x + dx, y: windowStartOrigin.y + dy))
    }

    override func mouseUp(with event: NSEvent) {
        if didDrag {
            if let origin = window?.frame.origin {
                UserDefaults.standard.set(NSStringFromPoint(origin), forKey: "petOrigin")
            }
            return
        }
        if event.clickCount >= 2 {
            onDoubleClick?()
        } else {
            onSingleClick?()
        }
    }

    override func rightMouseDown(with event: NSEvent) {
        onContextMenu?(event)
    }
}

// MARK: - Dark Speech Bubble Panel

private final class SpeechBubblePanel: NSPanel {
    private let textLabel = NSTextField(wrappingLabelWithString: "")
    private var dismissTimer: Timer?

    init() {
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: 220, height: 54),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        level = .floating
        collectionBehavior = [.canJoinAllSpaces, .transient]

        let box = NSView(frame: NSRect(x: 0, y: 0, width: 220, height: 54))
        box.wantsLayer = true
        box.layer?.cornerRadius = 12
        box.layer?.backgroundColor = darkSurfaceColor.cgColor
        box.layer?.borderWidth = 1
        box.layer?.borderColor = NSColor.white.withAlphaComponent(0.14).cgColor

        textLabel.font = .systemFont(ofSize: 12, weight: .medium)
        textLabel.textColor = inkColor
        textLabel.maximumNumberOfLines = 3
        textLabel.frame = NSRect(x: 12, y: 10, width: 196, height: 34)
        box.addSubview(textLabel)
        contentView = box
    }

    func show(message: String, relativeTo petFrame: NSRect) {
        textLabel.stringValue = message
        let fitting = textLabel.sizeThatFits(NSSize(width: 210, height: 120))
        let width = max(140, min(240, ceil(fitting.width) + 24))
        let height = max(36, ceil(fitting.height) + 20)
        setContentSize(NSSize(width: width, height: height))
        contentView?.frame = NSRect(x: 0, y: 0, width: width, height: height)
        textLabel.frame = NSRect(x: 12, y: 10, width: width - 24, height: height - 20)

        let x = petFrame.midX - width / 2
        let y = petFrame.maxY + 8
        setFrameOrigin(NSPoint(x: x, y: y))
        orderFront(nil)

        dismissTimer?.invalidate()
        dismissTimer = Timer.scheduledTimer(withTimeInterval: 3.5, repeats: false) { [weak self] _ in
            self?.orderOut(nil)
        }
    }
}

// MARK: - Dark Quota Bubble Popover (Colored Progress Bars)

private final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

private final class QuotaPopoverController: NSViewController {
    private let panelWidth: CGFloat = 340
    private let moodBadge = NSTextField(labelWithString: "待机")
    private let skinLabel = NSTextField(labelWithString: "皮肤: Default")
    private let balanceLabel = NSTextField(labelWithString: "DeepSeek: —")
    private let noticeLabel = NSTextField(labelWithString: "")
    private let scrollView = NSScrollView()
    private let refreshButton: NSButton
    private let dashboardButton: NSButton
    private let quitButton: NSButton

    init(target: AnyObject, refreshAction: Selector, dashboardAction: Selector, quitAction: Selector) {
        refreshButton = NSButton(title: "刷新", target: target, action: refreshAction)
        dashboardButton = NSButton(title: "打开 0-Token 看板", target: target, action: dashboardAction)
        quitButton = NSButton(title: "退出", target: target, action: quitAction)
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) {
        return nil
    }

    private func barColor(for percent: Double) -> NSColor {
        if percent >= 50.0 {
            return NSColor(srgbRed: 0.22, green: 0.88, blue: 0.72, alpha: 1)
        }
        if percent >= 20.0 {
            return NSColor(srgbRed: 0.98, green: 0.75, blue: 0.24, alpha: 1)
        }
        return NSColor(srgbRed: 0.98, green: 0.36, blue: 0.38, alpha: 1)
    }

    private func styleCard(_ view: NSView, radius: CGFloat, fill: NSColor, border: CGFloat = 1) {
        view.wantsLayer = true
        view.layer?.cornerRadius = radius
        view.layer?.backgroundColor = fill.cgColor
        view.layer?.borderWidth = border
        view.layer?.borderColor = NSColor.white.withAlphaComponent(0.10).cgColor
    }

    override func loadView() {
        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: panelWidth, height: 280))
        root.appearance = NSAppearance(named: .darkAqua)
        styleCard(root, radius: 12, fill: darkSurfaceColor, border: 1)
        view = root

        let title = NSTextField(labelWithString: "AI Workbench · 额度气泡")
        title.font = .systemFont(ofSize: 14, weight: .semibold)
        title.textColor = inkColor
        title.frame = NSRect(x: 14, y: 14, width: 190, height: 20)
        root.addSubview(title)

        moodBadge.alignment = .center
        moodBadge.font = .systemFont(ofSize: 11, weight: .semibold)
        moodBadge.frame = NSRect(x: 206, y: 13, width: 58, height: 20)
        styleCard(moodBadge, radius: 6, fill: NSColor.white.withAlphaComponent(0.08), border: 0)
        root.addSubview(moodBadge)

        refreshButton.frame = NSRect(x: 270, y: 9, width: 56, height: 28)
        root.addSubview(refreshButton)

        skinLabel.font = .systemFont(ofSize: 11, weight: .regular)
        skinLabel.textColor = mutedColor
        skinLabel.frame = NSRect(x: 14, y: 38, width: 312, height: 15)
        root.addSubview(skinLabel)

        let summaryCard = FlippedView(frame: NSRect(x: 14, y: 58, width: panelWidth - 28, height: 50))
        styleCard(summaryCard, radius: 10, fill: darkCardColor, border: 1)
        root.addSubview(summaryCard)

        balanceLabel.font = .monospacedDigitSystemFont(ofSize: 13, weight: .semibold)
        balanceLabel.textColor = inkColor
        balanceLabel.frame = NSRect(x: 10, y: 8, width: panelWidth - 48, height: 18)
        summaryCard.addSubview(balanceLabel)

        noticeLabel.font = .systemFont(ofSize: 10.5)
        noticeLabel.textColor = mutedColor
        noticeLabel.frame = NSRect(x: 10, y: 28, width: panelWidth - 48, height: 14)
        summaryCard.addSubview(noticeLabel)

        scrollView.drawsBackground = false
        scrollView.borderType = .noBorder
        scrollView.hasVerticalScroller = true
        scrollView.autohidesScrollers = true
        root.addSubview(scrollView)

        root.addSubview(dashboardButton)
        root.addSubview(quitButton)
    }

    func update(snapshot: QuotaSnapshot?, error: Error?, skinName: String) -> NSSize {
        let mood = error == nil ? (snapshot?.mood ?? .idle) : .alert
        moodBadge.stringValue = error == nil ? mood.title : "离线"
        moodBadge.textColor = mood.tint
        skinLabel.stringValue = "当前皮肤: \(skinName) · 双击桌宠或点菜单切换"

        if let ds = snapshot?.deepSeek, let total = ds.total {
            balanceLabel.stringValue = "DeepSeek 余额: \(ds.currencySymbol)\(total)"
        } else {
            balanceLabel.stringValue = "DeepSeek 余额: —"
        }

        if let error {
            noticeLabel.stringValue = "无法连接 \(dashboardURL.absoluteString): \(error.localizedDescription)"
            noticeLabel.textColor = PetMood.alert.tint
        } else if let dsErr = snapshot?.deepSeek.error {
            noticeLabel.stringValue = dsErr
            noticeLabel.textColor = mutedColor
        } else {
            let running = snapshot?.runningTasks ?? 0
            noticeLabel.stringValue = running > 0 ? "运行中任务: \(running)" : "0-Token 本地监控中"
            noticeLabel.textColor = mutedColor
        }

        let rows = snapshot?.rows ?? []
        let innerWidth = panelWidth - 28
        var docHeight: CGFloat = 0
        for (i, row) in rows.enumerated() {
            docHeight += (row.percent != nil ? 44 : 30)
            if i + 1 < rows.count { docHeight += 6 }
        }
        if rows.isEmpty {
            docHeight = 36
        }

        let listHeight = min(max(40, docHeight), 220)
        scrollView.frame = NSRect(x: 14, y: 116, width: innerWidth, height: listHeight)

        let docView = FlippedView(frame: NSRect(x: 0, y: 0, width: innerWidth, height: max(listHeight, docHeight)))
        if rows.isEmpty {
            let empty = NSTextField(labelWithString: "暂无额度观测数据")
            empty.font = .systemFont(ofSize: 12)
            empty.textColor = mutedColor
            empty.frame = NSRect(x: 6, y: 8, width: innerWidth - 12, height: 18)
            docView.addSubview(empty)
        } else {
            var y: CGFloat = 0
            for row in rows {
                let rowHeight: CGFloat = row.percent != nil ? 44 : 30
                let card = FlippedView(frame: NSRect(x: 0, y: y, width: innerWidth, height: rowHeight))
                styleCard(card, radius: 8, fill: darkCardColor, border: 0.5)

                let nameField = NSTextField(labelWithString: row.label)
                nameField.font = .systemFont(ofSize: 11.5, weight: .medium)
                nameField.textColor = inkColor
                nameField.frame = NSRect(x: 10, y: 6, width: 170, height: 16)
                card.addSubview(nameField)

                let valColor = row.percent.map { barColor(for: $0) } ?? inkColor
                let valField = NSTextField(labelWithString: row.detail)
                valField.font = .monospacedDigitSystemFont(ofSize: 11.5, weight: .semibold)
                valField.textColor = valColor
                valField.alignment = .right
                valField.frame = NSRect(x: 182, y: 6, width: innerWidth - 192, height: 16)
                card.addSubview(valField)

                if let pct = row.percent {
                    let trackWidth = innerWidth - 20
                    let track = NSView(frame: NSRect(x: 10, y: 28, width: trackWidth, height: 6))
                    track.wantsLayer = true
                    track.layer?.cornerRadius = 3
                    track.layer?.backgroundColor = NSColor.white.withAlphaComponent(0.12).cgColor

                    let fillWidth = pct <= 0 ? 0 : max(4, trackWidth * CGFloat(pct / 100.0))
                    let fill = NSView(frame: NSRect(x: 0, y: 0, width: fillWidth, height: 6))
                    fill.wantsLayer = true
                    fill.layer?.cornerRadius = 3
                    fill.layer?.backgroundColor = barColor(for: pct).cgColor
                    track.addSubview(fill)
                    card.addSubview(track)
                }

                docView.addSubview(card)
                y += rowHeight + 6
            }
        }
        scrollView.documentView = docView

        let footerY = 124 + listHeight
        dashboardButton.frame = NSRect(x: 14, y: footerY, width: 196, height: 30)
        quitButton.frame = NSRect(x: panelWidth - 94, y: footerY, width: 80, height: 30)
        let size = NSSize(width: panelWidth, height: footerY + 42)
        view.setFrameSize(size)
        return size
    }
}

// MARK: - App Controller

private final class PetController: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let selectedSkinDefaultsKey = "selectedSkinId"
    private let quotaClient = QuotaClient()
    private let bubble = SpeechBubblePanel()
    private var statusItem: NSStatusItem!
    private var petWindow: NSPanel!
    private var stageView: PetStageView!
    private var popover: NSPopover!
    private var quotaController: QuotaPopoverController!

    private var skins: [PetSkin] = []
    private var activeSkin: PetSkin?
    private var currentMood: PetMood = .idle
    private var lastSnapshot: QuotaSnapshot?
    private var lastError: Error?
    private var pollTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        loadSkins()
        setupPetWindow()
        setupStatusItem()
        setupPopover()
        refreshUI()
        pollQuota(forceRefresh: false)

        pollTimer = Timer.scheduledTimer(withTimeInterval: 10.0, repeats: true) { [weak self] _ in
            self?.pollQuota(forceRefresh: false)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        pollTimer?.invalidate()
        quotaClient.stop()
    }

    private func loadSkins() {
        skins = PetSkin.discoverAll()
        let savedId = UserDefaults.standard.string(forKey: selectedSkinDefaultsKey)
        if let savedId, let matched = skins.first(where: { $0.id == savedId }) {
            activeSkin = matched
        } else {
            activeSkin = skins.first(where: { $0.id == "default" }) ?? skins.first
        }
    }

    private func setupPetWindow() {
        let size = activeSkin?.displaySize ?? NSSize(width: 140, height: 180)
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        var origin = NSPoint(x: screenFrame.maxX - size.width - 36, y: screenFrame.minY + 36)
        if let savedOrigin = UserDefaults.standard.string(forKey: "petOrigin") {
            let parsed = NSPointFromString(savedOrigin)
            if screenFrame.contains(NSRect(origin: parsed, size: NSSize(width: 40, height: 40))) {
                origin = parsed
            }
        }

        petWindow = NSPanel(
            contentRect: NSRect(origin: origin, size: size),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        petWindow.isOpaque = false
        petWindow.backgroundColor = .clear
        petWindow.hasShadow = false
        petWindow.level = .floating
        petWindow.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]

        stageView = PetStageView(frame: NSRect(origin: .zero, size: size))
        stageView.autoresizingMask = [.width, .height]
        stageView.onSingleClick = { [weak self] in self?.handleSingleClick() }
        stageView.onDoubleClick = { [weak self] in self?.togglePopoverFromPet() }
        stageView.onContextMenu = { [weak self] event in self?.showContextMenu(event) }

        petWindow.contentView = stageView
        petWindow.orderFront(nil)
    }

    private func setupStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "🐾"
        rebuildStatusMenu()
    }

    private func setupPopover() {
        quotaController = QuotaPopoverController(
            target: self,
            refreshAction: #selector(handleRefreshQuota),
            dashboardAction: #selector(handleOpenDashboard),
            quitAction: #selector(handleQuit)
        )
        popover = NSPopover()
        popover.behavior = .transient
        popover.appearance = NSAppearance(named: .darkAqua)
        popover.contentViewController = quotaController
        popover.delegate = self
    }

    private func buildMenu() -> NSMenu {
        let menu = NSMenu()
        menu.addItem(withTitle: "显示额度气泡", action: #selector(handleShowPopover), keyEquivalent: "q")
        menu.addItem(withTitle: "刷新额度", action: #selector(handleRefreshQuota), keyEquivalent: "r")
        menu.addItem(withTitle: "打开 0-Token 看板", action: #selector(handleOpenDashboard), keyEquivalent: "d")
        menu.addItem(.separator())

        let switchItem = NSMenuItem(title: "Switch Skin", action: nil, keyEquivalent: "")
        let skinSubmenu = NSMenu(title: "Switch Skin")
        if skins.isEmpty {
            let empty = NSMenuItem(title: "No skins found (vector mode)", action: nil, keyEquivalent: "")
            empty.isEnabled = false
            skinSubmenu.addItem(empty)
        } else {
            for skin in skins {
                let item = NSMenuItem(title: skin.name, action: #selector(handleSwitchSkin(_:)), keyEquivalent: "")
                item.target = self
                item.representedObject = skin.id
                item.state = (skin.id == activeSkin?.id) ? .on : .off
                skinSubmenu.addItem(item)
            }
        }
        skinSubmenu.addItem(.separator())
        let rescan = NSMenuItem(title: "Rescan Skins", action: #selector(handleRescanSkins), keyEquivalent: "")
        rescan.target = self
        skinSubmenu.addItem(rescan)
        switchItem.submenu = skinSubmenu
        menu.addItem(switchItem)

        let toggleVis = NSMenuItem(
            title: petWindow.isVisible ? "隐藏桌宠" : "显示桌宠",
            action: #selector(handleTogglePetVisibility),
            keyEquivalent: ""
        )
        toggleVis.target = self
        menu.addItem(toggleVis)
        menu.addItem(.separator())

        let quitItem = NSMenuItem(title: "退出 WorkbenchPet", action: #selector(handleQuit), keyEquivalent: "w")
        quitItem.target = self
        menu.addItem(quitItem)

        for item in menu.items where item.target == nil && item.action != nil {
            item.target = self
        }
        return menu
    }

    private func rebuildStatusMenu() {
        statusItem.menu = buildMenu()
    }

    private func showContextMenu(_ event: NSEvent) {
        let menu = buildMenu()
        NSMenu.popUpContextMenu(menu, with: event, for: stageView)
    }

    private func refreshUI() {
        if let size = activeSkin?.displaySize, petWindow.frame.size != size {
            var frame = petWindow.frame
            frame.size = size
            petWindow.setFrame(frame, display: true)
        }
        stageView.configure(skin: activeSkin, mood: currentMood)

        let badge = currentMood == .working ? "⚡" : (currentMood == .alert ? "⚠️" : "🐾")
        statusItem.button?.title = badge

        if popover.isShown {
            let size = quotaController.update(
                snapshot: lastSnapshot,
                error: lastError,
                skinName: activeSkin?.name ?? "Vector"
            )
            popover.contentSize = size
        }
        rebuildStatusMenu()
    }

    private func pollQuota(forceRefresh: Bool) {
        quotaClient.fetchQuota(forceRefresh: forceRefresh) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success(let snapshot):
                self.lastSnapshot = snapshot
                self.lastError = nil
                self.currentMood = snapshot.mood
            case .failure(let error):
                self.lastError = error
                self.currentMood = .alert
            }
            self.refreshUI()
        }
    }

    private func handleSingleClick() {
        let skinName = activeSkin?.name ?? "Vector"
        let text: String
        if let snapshot = lastSnapshot {
            if snapshot.runningTasks > 0 {
                text = "[\(skinName)] 正在执行 \(snapshot.runningTasks) 个任务"
            } else if let first = snapshot.rows.first {
                text = "[\(skinName)] \(first.label): \(first.detail)"
            } else {
                text = "[\(skinName)] 待命中 · 双击查看额度"
            }
        } else {
            text = "[\(skinName)] 未连接看板 · 双击查看详情"
        }
        bubble.show(message: text, relativeTo: petWindow.frame)
    }

    private func togglePopoverFromPet() {
        if popover.isShown {
            popover.performClose(nil)
            return
        }
        let size = quotaController.update(
            snapshot: lastSnapshot,
            error: lastError,
            skinName: activeSkin?.name ?? "Vector"
        )
        popover.contentSize = size
        popover.show(relativeTo: stageView.bounds, of: stageView, preferredEdge: .minX)
    }

    @objc private func handleShowPopover() {
        if !petWindow.isVisible {
            petWindow.orderFront(nil)
        }
        togglePopoverFromPet()
    }

    @objc private func handleRefreshQuota() {
        pollQuota(forceRefresh: true)
    }

    @objc private func handleOpenDashboard() {
        NSWorkspace.shared.open(dashboardURL)
    }

    @objc private func handleSwitchSkin(_ sender: NSMenuItem) {
        guard let skinId = sender.representedObject as? String,
              let chosen = skins.first(where: { $0.id == skinId }) else { return }
        activeSkin = chosen
        UserDefaults.standard.set(chosen.id, forKey: selectedSkinDefaultsKey)
        refreshUI()
        bubble.show(message: "已切换皮肤: \(chosen.name)", relativeTo: petWindow.frame)
    }

    @objc private func handleRescanSkins() {
        loadSkins()
        refreshUI()
    }

    @objc private func handleTogglePetVisibility() {
        if petWindow.isVisible {
            petWindow.orderOut(nil)
        } else {
            petWindow.orderFront(nil)
        }
        rebuildStatusMenu()
    }

    @objc private func handleQuit() {
        NSApp.terminate(nil)
    }
}

private let app = NSApplication.shared
private let controller = PetController()
app.delegate = controller
app.run()
