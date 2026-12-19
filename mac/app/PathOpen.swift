// パスを開く (Mac 版) の常駐アプリ。
//
// 動き方は、どこから起動されたかで変わる:
//   ダウンロードした場所など     入れる・入れ替える画面を出し、~/Applications/パスを開く.app に入れて常駐を始める
//   ~/Applications/パスを開く.app  常駐に「設定を出して」と伝える (常駐していなければ始める)
//   --resident (launchd から)    メニューバーに常駐し、キーが押されたらクリップボードのパスを開く
//   --selftest <フォルダ>        画面を出さずに、キーの読み書き・登録・画面の絵 (PNG) を確かめる
//
// パスを直して探す処理は Resources/path_open_mac.js (osascript で動かす)。ここは常駐・キー・画面・入れる/外す。
// JS とのやり取りは標準入出力の 1 行 1 JSON: 初めに {"text": …} を渡し、JS は「@UI {…}」の行で画面を頼み、一覧のときは {"pick": 番号} を待つ。
//
// 試験用の環境変数: PATHOPEN_TEST=1 (launchd のラベルを分け、画面・メニューバーを出さない)・CFFIXED_USER_HOME (ホームの差し替え)・
//   PATH_OPEN_TEXT (クリップボードの代わりの文字)
import AppKit
import Carbon.HIToolbox
import Security

let appTitle = "パスを開く"
let bundleID = "io.github.miyafcos.pathopen"
let env = ProcessInfo.processInfo.environment
let testing = env["PATHOPEN_TEST"] == "1"
let agentLabel = testing ? bundleID + ".test" : bundleID
let fm = FileManager.default
let home = URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
let supportDir = home.appendingPathComponent("Library/Application Support/PathOpen", isDirectory: true)
let settingsURL = supportDir.appendingPathComponent("settings.json")
let statusURL = supportDir.appendingPathComponent("status.json")
let welcomeURL = supportDir.appendingPathComponent("welcome")  // 入れた直後の印。常駐が設定画面を「入れました。」付きで出して消す
let installedApp = home.appendingPathComponent("Applications/パスを開く.app", isDirectory: true)
let agentURL = home.appendingPathComponent("Library/LaunchAgents/\(agentLabel).plist")
let showName = Notification.Name(agentLabel + ".show")
let fireName = Notification.Name(agentLabel + ".fire")  // 試験のときだけ受ける
let buildNumber = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0"

struct Failure: Error { let text: String }

func readJSON(_ url: URL) -> [String: Any] {
    guard let d = try? Data(contentsOf: url) else { return [:] }
    return (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] ?? [:]
}

func writeJSON(_ url: URL, _ value: [String: Any]) throws {
    try fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]).write(to: url, options: .atomic)
}

@discardableResult
func runTool(_ path: String, _ args: [String]) -> Int32 {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    p.standardOutput = FileHandle.nullDevice
    p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return -1 }
    p.waitUntilExit()
    return p.terminationStatus
}

// MARK: - キー

struct Hotkey: Equatable {
    var keyCode: UInt32
    var mods: UInt32  // Carbon の修飾キー

    static let modifiers: [(name: String, carbon: UInt32, flag: NSEvent.ModifierFlags)] = [
        ("Control", UInt32(controlKey), .control), ("Option", UInt32(optionKey), .option),
        ("Shift", UInt32(shiftKey), .shift), ("Command", UInt32(cmdKey), .command)]
    static let keys: [String: Int] = [
        "A": kVK_ANSI_A, "B": kVK_ANSI_B, "C": kVK_ANSI_C, "D": kVK_ANSI_D, "E": kVK_ANSI_E, "F": kVK_ANSI_F, "G": kVK_ANSI_G,
        "H": kVK_ANSI_H, "I": kVK_ANSI_I, "J": kVK_ANSI_J, "K": kVK_ANSI_K, "L": kVK_ANSI_L, "M": kVK_ANSI_M, "N": kVK_ANSI_N,
        "O": kVK_ANSI_O, "P": kVK_ANSI_P, "Q": kVK_ANSI_Q, "R": kVK_ANSI_R, "S": kVK_ANSI_S, "T": kVK_ANSI_T, "U": kVK_ANSI_U,
        "V": kVK_ANSI_V, "W": kVK_ANSI_W, "X": kVK_ANSI_X, "Y": kVK_ANSI_Y, "Z": kVK_ANSI_Z,
        "0": kVK_ANSI_0, "1": kVK_ANSI_1, "2": kVK_ANSI_2, "3": kVK_ANSI_3, "4": kVK_ANSI_4, "5": kVK_ANSI_5, "6": kVK_ANSI_6,
        "7": kVK_ANSI_7, "8": kVK_ANSI_8, "9": kVK_ANSI_9,
        "F1": kVK_F1, "F2": kVK_F2, "F3": kVK_F3, "F4": kVK_F4, "F5": kVK_F5, "F6": kVK_F6, "F7": kVK_F7, "F8": kVK_F8,
        "F9": kVK_F9, "F10": kVK_F10, "F11": kVK_F11, "F12": kVK_F12]
    static let standard = Hotkey(keyCode: UInt32(kVK_ANSI_O), mods: UInt32(controlKey | optionKey))

    static func name(_ code: UInt32) -> String? { keys.first { $0.value == Int(code) }?.key }

    var text: String {  // 保存する書き方 (Control+Option+O)
        (Hotkey.modifiers.filter { mods & $0.carbon != 0 }.map { $0.name } + [Hotkey.name(keyCode) ?? "?"]).joined(separator: "+")
    }
    var label: String { text.replacingOccurrences(of: "+", with: " + ") }

    init(keyCode: UInt32, mods: UInt32) { self.keyCode = keyCode; self.mods = mods }

    init?(text: String) {
        let parts = text.split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }
        guard let last = parts.last, let code = Hotkey.keys[last.uppercased()] else { return nil }
        var m: UInt32 = 0
        for p in parts.dropLast() {
            guard let hit = Hotkey.modifiers.first(where: { $0.name.lowercased() == p.lowercased() }) else { return nil }
            m |= hit.carbon
        }
        self.init(keyCode: UInt32(code), mods: m)
        if reason != nil { return nil }
    }

    init(event: NSEvent) {
        var m: UInt32 = 0
        for x in Hotkey.modifiers where event.modifierFlags.contains(x.flag) { m |= x.carbon }
        self.init(keyCode: UInt32(event.keyCode), mods: m)
    }

    /// 使えない組み合わせなら、その理由 (画面にそのまま出す)
    var reason: String? {
        if Hotkey.name(keyCode) == nil { return "英字・数字・F1〜F12 のどれかのキーと組み合わせてください。" }
        let count = Hotkey.modifiers.filter { mods & $0.carbon != 0 }.count
        if count < 2 || mods & UInt32(controlKey | optionKey) == 0 {
            return "Control と Option のように、2 つ以上のキーといっしょに押してください。(例: Control + Option + P)"
        }
        return nil
    }

    /// macOS が使っている組み合わせか (スクリーンショットや画面の切り替えなど)
    var usedBySystem: Bool {
        var ref: Unmanaged<CFArray>?
        guard CopySymbolicHotKeys(&ref) == noErr, let list = ref?.takeRetainedValue() as? [[String: Any]] else { return false }
        let mask = UInt32(controlKey | optionKey | shiftKey | cmdKey)
        return list.contains { d in
            (d["kHISymbolicHotKeyEnabled"] as? Bool ?? false)
                && (d["kHISymbolicHotKeyCode"] as? NSNumber)?.uint32Value == keyCode
                && ((d["kHISymbolicHotKeyModifiers"] as? NSNumber)?.uint32Value ?? 0) & mask == mods
        }
    }

    static func load() -> Hotkey { Hotkey(text: readJSON(settingsURL)["hotkey"] as? String ?? "") ?? standard }

    func save() throws {
        var d = readJSON(settingsURL)
        d["hotkey"] = text
        try writeJSON(settingsURL, d)
    }
}

/// キーを 1 つ登録して待つ
final class KeyListener {
    private var ref: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private let onPress: () -> Void

    init(onPress: @escaping () -> Void) {
        self.onPress = onPress
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, me in
            Unmanaged<KeyListener>.fromOpaque(me!).takeUnretainedValue().onPress()
            return noErr
        }, 1, &spec, Unmanaged.passUnretained(self).toOpaque(), &handler)
    }

    func register(_ hk: Hotkey) -> Bool {
        unregister()
        // kEventHotKeyExclusive (1): 相手も同じ指定で登録しているときだけ失敗する。ふつうの登録をしたアプリとは重なり、そのアプリには届かなくなる
        // (指定しないと、1 回押しただけで両方のアプリが動いてしまう)
        return RegisterEventHotKey(hk.keyCode, hk.mods, EventHotKeyID(signature: 0x50614F70, id: 1), GetApplicationEventTarget(), 1, &ref) == noErr
    }

    /// いま待っているか
    var active: Bool { ref != nil }

    func unregister() {
        if let r = ref { UnregisterEventHotKey(r) }
        ref = nil
    }
}

// MARK: - 画面の部品

func label(_ text: String, size: CGFloat = 13, bold: Bool = false, color: NSColor = .labelColor, width: CGFloat = 520) -> NSTextField {
    let t = NSTextField(wrappingLabelWithString: text)
    t.font = bold ? .boldSystemFont(ofSize: size) : .systemFont(ofSize: size)
    t.textColor = color
    t.isSelectable = false
    t.preferredMaxLayoutWidth = width
    return t
}

/// 「できた」を表す緑。明るい画面では濃く、暗い画面では明るくする
let okColor = NSColor(name: nil) { a in
    a.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? .systemGreen : NSColor(red: 0.11, green: 0.43, blue: 0.16, alpha: 1)
}

/// 全画面のアプリを使っているときも、その上に出す
func floatEverywhere(_ w: NSWindow) {
    w.level = .floating
    w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
}

func bringToFront(_ w: NSWindow) {
    if testing { return }
    NSApp.activate(ignoringOtherApps: true)
    w.center()
    w.makeKeyAndOrderFront(nil)
    w.orderFrontRegardless()
}

@discardableResult
func ask(_ text: String, info: String, buttons: [String], warning: Bool = false) -> Int {
    if testing { print("[画面] \(text) \(info) / \(buttons.joined(separator: " "))"); return 0 }
    let a = NSAlert()
    a.messageText = text
    a.informativeText = info
    a.alertStyle = warning ? .warning : .informational
    buttons.forEach { a.addButton(withTitle: $0) }
    floatEverywhere(a.window)
    NSApp.activate(ignoringOtherApps: true)
    return a.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
}

/// メニューバーのマーク。アプリのアイコンと同じ「開いたフォルダ」の図形 (座標は make_icon.py と同じ)。色は明るい・暗いメニューバーに合わせて変わる
func menuIcon(width: CGFloat = 19) -> NSImage {
    let back: [(CGFloat, CGFloat)] = [(190, 250), (420, 250), (490, 330), (770, 330), (770, 740), (190, 740)]
    let front: [(CGFloat, CGFloat)] = [(300, 450), (880, 450), (770, 745), (185, 745)]
    let k = width / 760
    let img = NSImage(size: NSSize(width: width, height: width * 560 / 760), flipped: true) { _ in
        for (points, alpha) in [(back, CGFloat(0.5)), (front, CGFloat(1))] {
            let p = NSBezierPath()
            for (i, q) in points.enumerated() {
                let at = NSPoint(x: (q.0 - 153) * k, y: (q.1 - 217) * k)
                if i == 0 { p.move(to: at) } else { p.line(to: at) }
            }
            p.close()
            p.lineJoinStyle = .round
            p.lineWidth = 56 * k
            NSGraphicsContext.current?.compositingOperation = .copy  // 重なる所を濃くしない
            NSColor.black.withAlphaComponent(alpha).set()
            p.fill()
            p.stroke()
        }
        return true
    }
    img.isTemplate = true
    img.accessibilityDescription = appTitle
    return img
}

/// 設定画面: いまのキー・キーを変える・はじめのキーに戻す・試してみる・外す
final class SettingsWindow: NSObject, NSWindowDelegate {
    let window = NSWindow(contentRect: .zero, styleMask: [.titled, .closable], backing: .buffered, defer: false)
    private let header = label("入れました。", size: 18, bold: true, color: okColor)
    private let keyLabel = label("", size: 28, bold: true)
    private let status = label(" ")
    private var capturing = false
    private var monitor: Any?
    private unowned let owner: Resident

    init(owner: Resident) {
        self.owner = owner
        super.init()
        window.title = "パスを開く の設定"
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        let change = button("キーを変える", #selector(startCapture))
        let reset = button("はじめのキーに戻す", #selector(resetKey))
        let tryIt = button("試してみる", #selector(tryOut))
        let remove = button("この Mac から外す", #selector(uninstall))
        let close = button("閉じる", #selector(closeWindow))
        close.keyEquivalent = "\r"
        let bottom = NSStackView(views: [remove, NSView(), close])
        bottom.distribution = .fill
        let mark = NSImageView(image: menuIcon(width: 30))
        mark.contentTintColor = .labelColor
        let guide = NSStackView(views: [mark, label("この画面は、画面の右上にある、このマークを押すと出せます。\n見当たらないときは、Command + スペース を押して「パスを開く」と入れてください。")])
        guide.spacing = 12
        let stack = NSStackView(views: [
            header, label("いまのキー"), keyLabel,
            label("パスをコピーして、このキーを押すと、そのフォルダが開きます。"),
            NSStackView(views: [change, reset, tryIt]), status, guide, bottom])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.setCustomSpacing(20, after: guide)
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 20, right: 24)
        status.heightAnchor.constraint(greaterThanOrEqualToConstant: 52).isActive = true
        bottom.widthAnchor.constraint(equalToConstant: 520).isActive = true
        window.contentView = stack
        refresh(welcome: false)
    }

    private func button(_ title: String, _ action: Selector) -> NSButton {
        let b = NSButton(title: title, target: self, action: action)
        b.controlSize = .large
        return b
    }

    func refresh(welcome: Bool) {
        header.isHidden = !welcome
        keyLabel.stringValue = owner.hotkey.label
        keyLabel.textColor = .labelColor
        window.setContentSize(window.contentView!.fittingSize)
    }

    func show(welcome: Bool = false, note: String = "") {
        stopCapture()
        refresh(welcome: welcome)
        if welcome && note.isEmpty { say("「試してみる」を押すと、使い方をためせます。", ok: true) } else { say(note) }
        window.level = .floating  // 前に出る許しがもらえなくても、Finder の後ろに隠れないように。ほかのアプリへ移ったら戻す
        bringToFront(window)
    }

    func say(_ text: String, ok: Bool = false) {
        status.stringValue = text.isEmpty ? " " : text
        status.textColor = ok ? okColor : .systemRed
    }

    @objc func startCapture() {
        capturing = true
        owner.listener.unregister()  // 今のキーを押しても、開く動作をさせない
        keyLabel.stringValue = "新しいキーを押してください"
        keyLabel.textColor = .secondaryLabelColor
        say("使いたいキーを、いっしょに押してください。(例: Control + Option + P)\nやめるときは esc を押します。", ok: true)
        guard monitor == nil, !testing else { return }
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            self?.captured(Hotkey(event: e))
            return nil
        }
    }

    func captured(_ hk: Hotkey) {
        guard capturing else { return }
        if Int(hk.keyCode) == kVK_Escape && hk.mods == 0 { stopCapture(); say(""); return }
        if let r = hk.reason { say(r); return }
        if hk.usedBySystem { say("\(hk.label) は、この Mac の操作で使われています。別のキーにしてください。"); return }
        stopCapture(restore: false)
        apply(hk)
    }

    private func stopCapture(restore: Bool = true) {
        if let m = monitor { NSEvent.removeMonitor(m) }
        monitor = nil
        guard capturing else { return }
        capturing = false
        if restore { _ = owner.listener.register(owner.hotkey) }
        refresh(welcome: false)
    }

    @objc private func resetKey() {
        stopCapture()
        apply(.standard)
    }

    private func apply(_ hk: Hotkey) {
        let err = owner.change(to: hk)
        refresh(welcome: false)
        if err.isEmpty { say("\(hk.label) に変えました。パスをコピーして、このキーを押してみてください。", ok: true) } else { say(err) }
    }

    @objc func tryOut() {
        stopCapture()
        guard owner.listener.active else { return say(owner.busyNote) }
        window.level = .normal  // 開いた Finder を隠さない
        if !testing {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString("/Applications", forType: .string)
        }
        say("ためしのパス「/Applications」をコピーしました。\n\(owner.hotkey.label) を押してください。「アプリケーション」フォルダが開けば成功です。", ok: true)
    }

    @objc private func uninstall() {
        stopCapture()
        if ask("この Mac から外しますか？", info: "ゴミ箱に移します。あとで、もう一度入れることもできます。", buttons: ["やめる", "外す"]) == 1 { owner.uninstall() }
    }

    @objc private func closeWindow() { window.close() }

    func windowWillClose(_ n: Notification) { stopCapture() }

    func windowDidResignKey(_ n: Notification) {
        window.level = .normal
        if capturing { stopCapture(); say("") }  // 押されるのを待ったまま離れると、いまのキーが効かないままになる
    }
}

/// 候補の一覧: 数字キー・ダブルクリック・return で開く。esc で閉じる
final class Chooser: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSWindowDelegate {
    let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 860, height: 300), styleMask: [.titled, .closable, .resizable, .nonactivatingPanel], backing: .buffered, defer: false)
    private let table = NSTableView()
    private let rows: [String]
    private var done: ((Int) -> Void)?
    private var monitor: Any?

    init(raw: String, rows: [String], settings: @escaping () -> Void, done: @escaping (Int) -> Void) {
        self.rows = rows
        self.done = done
        self.openSettings = settings
        super.init()
        panel.title = appTitle
        floatEverywhere(panel)
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        let col = NSTableColumn(identifier: .init("path"))
        col.width = 800
        table.addTableColumn(col)
        table.headerView = nil
        table.rowHeight = 24
        table.dataSource = self
        table.delegate = self
        table.target = self
        table.doubleAction = #selector(openSelected)
        let scroll = NSScrollView()
        scroll.documentView = table
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        let open = NSButton(title: "開く", target: self, action: #selector(openSelected))
        let close = NSButton(title: "閉じる", target: self, action: #selector(cancel))
        let key = NSButton(title: "キーを変える…", target: self, action: #selector(toSettings))
        let bottom = NSStackView(views: [key, NSView(), close, open])
        bottom.distribution = .fill
        let stack = NSStackView(views: [label("コピーした文字: " + raw, color: .secondaryLabelColor, width: 810),
                                        label("どれを開きますか？ (数字キー・ダブルクリック・return で開く / esc で閉じる)", width: 810), scroll, bottom])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.edgeInsets = NSEdgeInsets(top: 16, left: 20, bottom: 16, right: 20)
        scroll.heightAnchor.constraint(equalToConstant: CGFloat(min(rows.count, 10)) * 26 + 8).isActive = true
        for v in [scroll, bottom] as [NSView] { v.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -40).isActive = true }
        panel.contentView = stack
        panel.setContentSize(NSSize(width: 860, height: stack.fittingSize.height))
        table.reloadData()
        table.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
    }

    private let openSettings: () -> Void

    func show() {
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self = self, e.window == self.panel else { return e }
            switch Int(e.keyCode) {
            case kVK_Escape: self.finish(-1)
            case kVK_Return, kVK_ANSI_KeypadEnter: self.openSelected()
            default:
                guard let n = Int(e.characters ?? ""), n >= 1, n <= self.rows.count else { return e }
                self.finish(n - 1)
            }
            return nil
        }
        bringToFront(panel)
        panel.makeFirstResponder(table)
    }

    private func finish(_ i: Int) {
        guard let d = done else { return }
        done = nil
        if let m = monitor { NSEvent.removeMonitor(m) }
        panel.close()
        d(i)
    }

    @objc private func openSelected() { if table.selectedRow >= 0 { finish(table.selectedRow) } }
    @objc private func cancel() { finish(-1) }
    @objc private func toSettings() { finish(-1); openSettings() }
    func windowWillClose(_ n: Notification) { finish(-1) }
    func numberOfRows(in t: NSTableView) -> Int { rows.count }
    func tableView(_ t: NSTableView, viewFor c: NSTableColumn?, row: Int) -> NSView? {
        let f = NSTextField(labelWithString: rows[row])
        f.lineBreakMode = .byTruncatingMiddle
        f.toolTip = rows[row]
        return f
    }
}

// MARK: - パスを直して開く (JS を 1 回動かす)

/// 「見つかりませんでした」などの知らせ。閉じるまで待つ画面 (runModal) で出すと、その間は次のキーの結果を出せないので、ふつうの画面で出す
final class Notice: NSObject {
    let panel = NSPanel(contentRect: .zero, styleMask: [.titled, .closable, .nonactivatingPanel], backing: .buffered, defer: false)
    private let openSettings: () -> Void

    init(_ text: String, settings: @escaping () -> Void) {
        openSettings = settings
        super.init()
        let parts = text.components(separatedBy: "\n\n")
        panel.title = appTitle
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        floatEverywhere(panel)
        let close = NSButton(title: "閉じる", target: self, action: #selector(closePanel))
        close.keyEquivalent = "\r"
        let bottom = NSStackView(views: [NSButton(title: "キーを変える…", target: self, action: #selector(toSettings)), NSView(), close])
        bottom.distribution = .fill
        let stack = NSStackView(views: [label(parts[0], size: 15, bold: true, width: 460)] + parts.dropFirst().map { label($0, width: 460) } + [bottom])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 18, right: 24)
        bottom.widthAnchor.constraint(equalToConstant: 460).isActive = true
        panel.contentView = stack
        panel.setContentSize(stack.fittingSize)
    }

    @objc private func closePanel() { panel.close() }
    @objc private func toSettings() { panel.close(); openSettings() }
}

final class Opener {
    private var process: Process?
    private var chooser: Chooser?
    private var notice: Notice?
    private var watchdog: DispatchWorkItem?
    private let settings: () -> Void
    private let limit = testing ? Double(env["PATHOPEN_LIMIT"] ?? "") ?? 120 : 120

    init(settings: @escaping () -> Void) { self.settings = settings }

    func open(_ text: String) {
        if process != nil {  // 動いている間にもう一度押されたら、一覧を前に出すだけ
            if let c = chooser { bringToFront(c.panel) }
            return
        }
        notice?.panel.close()
        notice = nil
        guard let js = Bundle.main.url(forResource: "path_open_mac", withExtension: "js") else { return broken() }
        let p = Process(), input = Pipe(), output = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-l", "JavaScript", js.path, "--host"]
        p.standardInput = input
        p.standardOutput = output
        p.standardError = FileHandle.nullDevice
        let lock = DispatchQueue(label: "pathopen.alerts"), allRead = DispatchSemaphore(value: 0)
        var alerts: [String] = []
        let finish: (Bool) -> Void = { [weak self] timedOut in
            guard let self = self, self.process === p else { return }
            self.watchdog?.cancel()
            self.process = nil
            self.chooser?.panel.close()
            self.chooser = nil
            if timedOut {
                return self.tell("時間がかかったので、探すのを止めました。\n\nもう一度キーを押してください。つながっていない共有サーバーやディスクがあると、時間がかかることがあります。")
            }
            let list = lock.sync { alerts }
            // 0 = 開いた / 4 = 見つからない・閉じた / 5 = 本体が自分で知らせたエラー。それ以外は動かせなかった
            if !list.isEmpty { self.tell(list.joined(separator: "\n\n")) } else if ![0, 4, 5].contains(p.terminationStatus) { self.broken() }
        }
        // 終わりは、出力の終わりではなくプロセスの終わりで見る (JS が起動した物が残ると、出力はいつまでも閉じない)
        p.terminationHandler = { _ in
            _ = allRead.wait(timeout: .now() + 2)
            DispatchQueue.main.async { finish(false) }
        }
        do { try p.run() } catch { return broken() }
        process = p
        watch(p, finish)
        DispatchQueue.global().async {
            Opener.send(input.fileHandleForWriting, ["text": text])
            var buffer = Data()
            while true {
                let d = output.fileHandleForReading.availableData
                if d.isEmpty { break }
                buffer.append(d)
                while let nl = buffer.firstIndex(of: 10) {
                    let line = buffer.subdata(in: buffer.startIndex..<nl)
                    buffer.removeSubrange(buffer.startIndex...nl)
                    guard line.starts(with: Array("@UI ".utf8)),
                          let o = (try? JSONSerialization.jsonObject(with: line.dropFirst(4))) as? [String: Any] else { continue }
                    if o["kind"] as? String == "alert" { lock.sync { alerts.append(o["text"] as? String ?? "") } }
                    if o["kind"] as? String == "choose" {
                        DispatchQueue.main.async {
                            self.watchdog?.cancel()  // 選んでいる間は止めない
                            self.choose(o) { i in
                                self.watch(p, finish)
                                DispatchQueue.global().async { Opener.send(input.fileHandleForWriting, ["pick": i]) }
                            }
                        }
                    }
                }
            }
            allRead.signal()
        }
    }

    /// 許可の画面に答えている間は JS が待つので長めに取る。それでも終わらなければ止め、次のキーが効くようにする
    private func watch(_ p: Process, _ finish: @escaping (Bool) -> Void) {
        watchdog?.cancel()
        let w = DispatchWorkItem { p.terminate(); finish(true) }
        watchdog = w
        DispatchQueue.main.asyncAfter(deadline: .now() + limit, execute: w)
    }

    private func choose(_ o: [String: Any], done: @escaping (Int) -> Void) {
        let rows = o["rows"] as? [String] ?? []
        if testing { return done(0) }
        let c = Chooser(raw: o["raw"] as? String ?? "", rows: rows, settings: settings) { [weak self] i in self?.chooser = nil; done(i) }
        chooser = c
        c.show()
    }

    private func tell(_ text: String) {
        if testing { print("[知らせ] \(text)"); fflush(stdout); return }
        let n = Notice(text, settings: settings)
        notice = n
        bringToFront(n.panel)
    }

    private func broken() {
        tell("うまく動きませんでした。\n\n渡された「パスを開く」を、もう一度ダブルクリックしてください。")
    }

    private static func send(_ h: FileHandle, _ o: [String: Any]) {
        guard var d = try? JSONSerialization.data(withJSONObject: o) else { return }
        d.append(10)
        signal(SIGPIPE, SIG_IGN)
        try? h.write(contentsOf: d)
    }
}

// MARK: - 常駐

final class Resident: NSObject, NSApplicationDelegate {
    var hotkey = Hotkey.load()
    lazy var listener = KeyListener { [weak self] in self?.openClipboard() }
    lazy var settingsWindow = SettingsWindow(owner: self)
    lazy var opener = Opener { [weak self] in self?.showSettings() }
    private var item: NSStatusItem?
    private var lockFD: Int32 = -1
    private var appWatch: DispatchSourceFileSystemObject?
    var busyNote: String { "\(hotkey.label) は、ほかのソフトが使っているため、いまは使えません。「キーを変える」を押して、別のキーにしてください。" }

    func applicationDidFinishLaunching(_ n: Notification) {
        try? fm.createDirectory(at: supportDir, withIntermediateDirectories: true)
        lockFD = Darwin.open(supportDir.appendingPathComponent("resident.lock").path, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        if lockFD >= 0 && flock(lockFD, LOCK_EX | LOCK_NB) != 0 { exit(0) }  // すでに常駐がいる
        let ok = listener.register(hotkey)
        if !testing { makeMenu() }
        let center = DistributedNotificationCenter.default()
        center.addObserver(self, selector: #selector(showSettings), name: showName, object: nil, suspensionBehavior: .deliverImmediately)
        if testing { center.addObserver(self, selector: #selector(openClipboard), name: fireName, object: nil, suspensionBehavior: .deliverImmediately) }
        writeStatus()
        watchApp()
        if !ok || fm.fileExists(atPath: welcomeURL.path) { showSettings() }
    }

    private func writeStatus() {
        try? writeJSON(statusURL, ["state": listener.active ? "ready" : "key_busy", "pid": Int(getpid()), "build": buildNumber, "hotkey": hotkey.text])
    }

    /// Finder で app がゴミ箱に入れられたら、自動起動の登録も消して終わる
    private func watchApp() {
        guard Bundle.main.bundleURL.resolvingSymlinksInPath().path == installedApp.resolvingSymlinksInPath().path else { return }
        let fd = Darwin.open(installedApp.path, O_EVTONLY | O_CLOEXEC)
        if fd < 0 { return }
        let s = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: [.rename, .delete], queue: .main)
        s.setEventHandler {
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                guard let self = self, self.appWatch != nil, !fm.fileExists(atPath: installedApp.path) else { return }
                try? removeInstalled()
                self.leave()
            }
        }
        s.resume()
        appWatch = s
    }

    private func leave() -> Never {
        runTool("/bin/launchctl", ["bootout", agentTarget()])  // 自分 (常駐) もここで終わる
        exit(0)
    }

    func applicationShouldHandleReopen(_ a: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showSettings()
        return false
    }

    @objc func showSettings() {
        let welcome = fm.fileExists(atPath: welcomeURL.path)
        if welcome { try? fm.removeItem(at: welcomeURL) }
        if settingsWindow.window.isVisible { return bringToFront(settingsWindow.window) }
        settingsWindow.show(welcome: welcome, note: listener.active ? "" : busyNote)
    }

    @objc func openClipboard() {
        opener.open(testing ? env["PATH_OPEN_TEXT"] ?? "" : NSPasteboard.general.string(forType: .string) ?? "")
    }

    private func makeMenu() {
        let i = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        i.button?.image = menuIcon()
        i.button?.toolTip = appTitle
        item = i
        refreshMenu()
    }

    private func refreshMenu() {
        let m = NSMenu()
        for (title, action) in [("コピーしたパスを開く（\(hotkey.label)）", #selector(openClipboard)), ("キーを変える・設定…", #selector(showSettings)), ("終了", #selector(quit))] {
            if action == #selector(quit) { m.addItem(.separator()) }
            let x = NSMenuItem(title: title, action: action, keyEquivalent: "")
            x.target = self
            m.addItem(x)
        }
        item?.menu = m
    }

    @objc private func quit() {
        if ask("パスを開く を終了しますか？", info: "終了すると、キーを押しても開かなくなります。Command + スペース で「パスを開く」を開くか、次に Mac を起動すると、また使えるようになります。", buttons: ["やめる", "終了"]) == 1 { exit(0) }
    }

    /// キーを変える。だめなら理由を返し、前のキーのままにする
    func change(to hk: Hotkey) -> String {
        let before = hotkey
        guard listener.register(hk) else {
            return "\(hk.label) は、ほかのソフトが使っています。別のキーにしてください。" + (listener.register(before) ? "\(before.label) のままです。" : "")
        }
        do { try hk.save() } catch {
            _ = listener.register(before)
            return "キーを保存できませんでした。\(before.label) のままです。"
        }
        hotkey = hk
        refreshMenu()
        writeStatus()
        return ""
    }

    func uninstall() {
        appWatch?.cancel()
        appWatch = nil
        do {
            try removeInstalled()
            ask("外しました。", info: "ゴミ箱に移しました。ダウンロードした「パスを開く」も、いらなければゴミ箱に入れてください。", buttons: ["閉じる"])
        } catch {
            ask("外しきれませんでした。", info: "次に開く Finder の画面で、「パスを開く」をゴミ箱に入れてください。", buttons: ["閉じる"], warning: true)
            NSWorkspace.shared.activateFileViewerSelecting([installedApp])
        }
        leave()
    }
}

// MARK: - 入れる・入れ替える・外す

/// 入っている app の版の番号 (Bundle は前に読んだ中身をキャッシュするので、入れ替えの前後で使えるようにファイルから読む)
func installedBuild() -> String? {
    guard let d = try? Data(contentsOf: installedApp.appendingPathComponent("Contents/Info.plist")) else { return nil }
    return ((try? PropertyListSerialization.propertyList(from: d, format: nil)) as? [String: Any])?["CFBundleVersion"] as? String
}

func agentTarget() -> String { "gui/\(getuid())/\(agentLabel)" }

/// 常駐を止めて、終わるまで待つ (前の常駐が残っていると、次の常駐は「もういる」と見て終わってしまう)
func stopAgent() {
    runTool("/bin/launchctl", ["bootout", agentTarget()])
    for _ in 0..<50 where residentRunning() { usleep(100_000) }
}

/// 常駐が動いているか (動いている間は、常駐がロックを持っている)
func residentRunning() -> Bool {
    let fd = Darwin.open(supportDir.appendingPathComponent("resident.lock").path, O_RDWR | O_CLOEXEC)
    if fd < 0 { return false }
    defer { close(fd) }
    return flock(fd, LOCK_EX | LOCK_NB) != 0
}

/// ログイン時の自動起動を登録し、常駐を始めて、動いたことまで確かめる
func startAgent() throws {
    let exe = installedApp.appendingPathComponent("Contents/MacOS/PathOpen").path
    var plist: [String: Any] = [
        "Label": agentLabel, "ProgramArguments": [exe, "--resident"], "RunAtLoad": true, "KeepAlive": ["SuccessfulExit": false],
        "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua", "AssociatedBundleIdentifiers": bundleID]
    if testing {
        plist["EnvironmentVariables"] = env.filter { $0.key.hasPrefix("PATH_OPEN") || $0.key.hasPrefix("PATHOPEN") || $0.key == "CFFIXED_USER_HOME" }
    }
    try fm.createDirectory(at: agentURL.deletingLastPathComponent(), withIntermediateDirectories: true)
    try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0).write(to: agentURL, options: .atomic)
    try? fm.removeItem(at: statusURL)
    stopAgent()
    runTool("/bin/launchctl", ["enable", agentTarget()])
    let failure = Failure(text: "常駐を始められませんでした。「システム設定」の「一般」>「ログイン項目と機能拡張」(古い macOS では「ログイン項目」) で、「パスを開く」が切になっていないかを見てください。")
    var tries = 0
    while runTool("/bin/launchctl", ["bootstrap", "gui/\(getuid())", agentURL.path]) != 0 {  // 外した直後は、登録が少しのあいだ断られることがある
        tries += 1
        if tries == 10 { throw failure }
        usleep(300_000)
    }
    let build = installedBuild()
    for _ in 0..<100 {
        if readJSON(statusURL)["build"] as? String == build, residentRunning() { return }
        usleep(200_000)
    }
    throw failure
}

func signatureOK(_ app: URL) -> Bool {
    var code: SecStaticCode?
    guard SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let c = code else { return false }
    return SecStaticCodeCheckValidity(c, SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSStrictValidate), nil) == errSecSuccess
}

/// 開いた app を ~/Applications に入れる。途中で失敗したら、前の版に戻す
func installSelf() throws {
    let dir = installedApp.deletingLastPathComponent()
    let new = dir.appendingPathComponent(".パスを開く.new.app"), old = dir.appendingPathComponent(".パスを開く.old.app")
    try fm.createDirectory(at: dir, withIntermediateDirectories: true)
    for x in [new, old] where fm.fileExists(atPath: x.path) { try fm.removeItem(at: x) }  // 前に途中で止まった残り
    try fm.copyItem(at: Bundle.main.bundleURL, to: new)
    guard signatureOK(new) else { try? fm.removeItem(at: new); throw Failure(text: "コピーした中身が元と合いませんでした。") }
    runTool("/usr/bin/xattr", ["-dr", "com.apple.quarantine", new.path])  // 開くことを許した app の写しで、同じ確認を 2 度出さない
    let had = fm.fileExists(atPath: installedApp.path)
    stopAgent()
    if had { try fm.moveItem(at: installedApp, to: old) }
    do {
        try fm.moveItem(at: new, to: installedApp)
        if !had { try fm.createDirectory(at: supportDir, withIntermediateDirectories: true); try Data().write(to: welcomeURL) }
        try startAgent()
    } catch {
        stopAgent()
        try? fm.removeItem(at: welcomeURL)
        if fm.fileExists(atPath: installedApp.path) { try? fm.removeItem(at: installedApp) }
        if had { try? fm.moveItem(at: old, to: installedApp); try? startAgent() } else { try? fm.removeItem(at: agentURL) }
        throw error
    }
    if had { try? fm.trashItem(at: old, resultingItemURL: nil) }
    if !testing { LSRegisterURL(installedApp as CFURL, true) }  // Spotlight などから見つかるように
}

/// 自動起動の登録と app を外す (キーの設定は残す)
func removeInstalled() throws {
    if fm.fileExists(atPath: agentURL.path) { try fm.removeItem(at: agentURL) }
    if fm.fileExists(atPath: installedApp.path) { try fm.trashItem(at: installedApp, resultingItemURL: nil) }
}

func showResidentSettings() {
    if #available(macOS 14, *), !testing, let pid = readJSON(statusURL)["pid"] as? Int, let r = NSRunningApplication(processIdentifier: pid_t(pid)) {
        NSApp.yieldActivation(to: r)  // 常駐の設定画面が前に出られるように
    }
    DistributedNotificationCenter.default().postNotificationName(showName, object: nil, userInfo: nil, deliverImmediately: true)
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.5))  // 送り終わる前に終わらないように
}

/// 常駐でない起動 (ダブルクリック)。終わったら終了する
func launcher() {
    let inPlace = Bundle.main.bundleURL.resolvingSymlinksInPath().path == installedApp.resolvingSymlinksInPath().path
    let have = installedBuild()
    do {
        if inPlace {
            if !residentRunning() { try startAgent() }
        } else if have == nil {
            if ask("パスを開く機能を、この Mac に入れますか？", info: "パスをコピーして \(Hotkey.load().label) を押すだけで、そのフォルダが開くようになります。",
                   buttons: ["入れる", "やめる"]) != 0 { return }
            try installSelf()
        } else if have! < buildNumber || !signatureOK(installedApp) {  // 版の番号は、作った日時 (12 桁) なので文字のまま比べる
            if ask("新しい版に入れ替えますか？", info: "いまのキー（\(Hotkey.load().label)）は、そのまま使えます。", buttons: ["入れ替える", "やめる"]) != 0 { return }
            try installSelf()
        } else {
            try startAgent()  // うまく動かないときに開き直す人のために、動いていても起動し直す
        }
        showResidentSettings()
    } catch {
        ask("うまくいきませんでした。", info: "もう一度「パスを開く」を開いてください。だめなときは、次の文を、渡してくれた人に伝えてください。\n\n"
            + ((error as? Failure)?.text ?? error.localizedDescription), buttons: ["閉じる"], warning: true)
        if testing { exit(1) }
    }
}

// MARK: - 画面を出さない確かめ

func selfTest(_ dir: String) -> Int32 {
    var bad = 0
    func check(_ name: String, _ ok: Bool) { print(ok ? "ok  " : "NG  ", name); if !ok { bad += 1 } }
    check("書き方を読んで戻す", ["Control+Option+O", "Control+Shift+F5", "Option+Command+1"].allSatisfy { Hotkey(text: $0)?.text == $0 })
    check("使わせない組み合わせ", ["Command+C", "Control+O", "O", "Shift+Command+3", "Control+Option+", ""].allSatisfy { Hotkey(text: $0) == nil })
    var pressed = 0
    let k = KeyListener { pressed += 1 }, hk = Hotkey(text: "Control+Option+Shift+F9")!
    check("キーを登録できる", k.register(hk))
    var e: EventRef?
    CreateEvent(nil, OSType(kEventClassKeyboard), UInt32(kEventHotKeyPressed), 0, 0, &e)
    SendEventToEventTarget(e, GetApplicationEventTarget())  // 自分のプロセスの中だけに送る
    check("押されたら呼ばれる", pressed == 1)
    let k2 = KeyListener {}
    check("使われているキーは登録できない", !k2.register(hk))
    k.unregister()
    check("外せば、また登録できる", k2.register(hk))
    k2.unregister()
    let r = Resident()
    func shot(_ v: NSView, _ name: String) {
        v.layoutSubtreeIfNeeded()
        guard let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return check(name, false) }
        NSColor.windowBackgroundColor.setFill()
        v.cacheDisplay(in: v.bounds, to: rep)
        check(name, (try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: dir + "/" + name + ".png"))) != nil)
    }
    let mark = NSImageView(image: menuIcon(width: 190))
    mark.frame = NSRect(x: 0, y: 0, width: 190, height: 140)
    shot(mark, "menu_icon")
    let s = r.settingsWindow
    s.show(welcome: true)
    shot(s.window.contentView!, "settings_welcome")
    s.startCapture()
    shot(s.window.contentView!, "settings_capture")
    s.captured(Hotkey(keyCode: UInt32(kVK_ANSI_C), mods: UInt32(cmdKey)))
    shot(s.window.contentView!, "settings_reason")
    s.captured(Hotkey(text: "Control+Option+Shift+F8")!)
    check("画面からキーを変えられる", r.hotkey.text == "Control+Option+Shift+F8" && Hotkey.load() == r.hotkey)
    shot(s.window.contentView!, "settings_changed")
    _ = k.register(r.hotkey)  // ほかのソフトが使っている状態にする
    r.listener.unregister()
    s.tryOut()
    shot(s.window.contentView!, "settings_busy")
    k.unregister()
    let n = Notice("このパスは見つかりませんでした。\n\n/Users/tanaka/会社 Dropbox/業務関係/数学/99_無いフォルダ/とても長い名前の資料が入っているはずの場所_最終版", settings: {})
    shot(n.panel.contentView!, "notice")
    let c = Chooser(raw: "業務関係/数学/13_進行マップ", rows: ["1. /Users/tanaka/会社 Dropbox/業務関係/数学/13_進行マップ", "2. /Users/tanaka/Dropbox/数学/13_進行マップ  (個人用の Dropbox)"], settings: {}, done: { _ in })
    shot(c.panel.contentView!, "chooser")
    check("macOS のキーの一覧を読める", Hotkey(keyCode: UInt32(kVK_ANSI_O), mods: UInt32(controlKey | optionKey)).usedBySystem == false)
    print(bad == 0 ? "不合格 0 件" : "不合格 \(bad) 件")
    return bad == 0 ? 0 : 1
}

// MARK: - 入口

let app = NSApplication.shared
let args = CommandLine.arguments
if let i = args.firstIndex(of: "--selftest"), args.count > i + 1 {
    app.setActivationPolicy(.prohibited)
    exit(selfTest(args[i + 1]))
} else if args.contains("--uninstall") {  // 試験用 (画面の［この Mac から外す］と同じ処理)
    do { try removeInstalled(); stopAgent(); print("外した") } catch { print("外せない: \(error)"); exit(1) }
} else if args.contains("--resident") {
    let resident = Resident()
    app.delegate = resident
    app.setActivationPolicy(testing ? .prohibited : .accessory)
    app.run()
} else {
    app.setActivationPolicy(testing ? .prohibited : .regular)
    launcher()
}
