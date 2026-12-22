// SLAI 算力面板 — macOS shell.
//
// Starts the local backend (`python3 -m scpanel serve --announce`), shows the panel in a
// WKWebView window, keeps a live summary in the menu bar and turns backend events into
// native notifications. Built with plain swiftc by build.sh; no Xcode project needed.
//
// Environment variables (all optional):
//   SCPANEL_PYTHON        python3 to use instead of the default search order
//   SCPANEL_DEMO=1        start the backend with --demo (synthetic data); runs next to a
//                         regular copy instead of handing over to it
//   SCPANEL_HOME          data directory, passed through to the backend
//   SCPANEL_BACKEND_DIR   directory that contains the scpanel package (default: inside the app)
//   SCPANEL_START_HIDDEN=1  do not open the window at launch (menu bar only)
//   SCPANEL_NO_NOTIFICATIONS=1  never ask for notification permission or post notifications
//   SCPANEL_WEB_INSPECTOR=1 allow the Safari Web Inspector to attach (macOS 13.3+)

import AppKit
import PDFKit
import ServiceManagement
import UniformTypeIdentifiers
import UserNotifications
import WebKit

// MARK: - Constants and small helpers

let kAppName = "SLAI 算力面板"
let kTokenHeader = "X-SCPanel-Token"
let kFrameName = "SLAIPanelMainWindow"
let kReadyTimeout: TimeInterval = 20
let kStopGrace: TimeInterval = 4
let kSummaryInterval: TimeInterval = 10
let kEventsInterval: TimeInterval = 15
let kMaxNotificationsPerBatch = 4
/// Smallest window content size at the normal zoom. The pages are laid out for this width and
/// more (`min-width` in scpanel/web/css/frame.css), so they never need to scroll sideways.
let kMinContentSize = NSSize(width: 880, height: 520)
/// Width of the small view under the menu bar icon, and the heights it may ask for.
let kMiniWidth: CGFloat = 372
let kMiniHeights: ClosedRange<CGFloat> = 220...720
let kMiniKeep: TimeInterval = 600
let kZoomKey = "pageZoom"

let processEnv = ProcessInfo.processInfo.environment
let demoMode = processEnv["SCPANEL_DEMO"] == "1"

/// PID of the backend child. Read by the crash signal handler and the atexit hook,
/// which cannot capture context, so it lives in a global.
var gChildPid: pid_t = 0

let clockFormatter: DateFormatter = {
    let f = DateFormatter()
    f.dateFormat = "HH:mm:ss"
    return f
}()

func logLine(_ message: String) {
    let line = "[SLAIPanel \(clockFormatter.string(from: Date()))] \(message)\n"
    FileHandle.standardError.write(Data(line.utf8))
}

func intValue(_ value: Any?) -> Int {
    if let n = value as? NSNumber { return n.intValue }
    if let s = value as? String, let i = Int(s) { return i }
    return 0
}

func htmlEscape(_ text: String) -> String {
    var out = ""
    for ch in text {
        switch ch {
        case "&": out += "&amp;"
        case "<": out += "&lt;"
        case ">": out += "&gt;"
        case "\"": out += "&quot;"
        case "'": out += "&#39;"
        default: out.append(ch)
        }
    }
    return out
}

func clip(_ text: String, _ limit: Int) -> String {
    let line = text.split(separator: "\n", omittingEmptySubsequences: true).first.map(String.init) ?? ""
    return line.count <= limit ? line : String(line.prefix(limit - 1)) + "…"
}

/// A timer that also fires while a menu is open or a modal panel is running.
@discardableResult
func schedule(_ interval: TimeInterval, repeats: Bool, _ block: @escaping () -> Void) -> Timer {
    let timer = Timer(timeInterval: interval, repeats: repeats) { _ in block() }
    timer.tolerance = min(1.0, interval / 10)
    RunLoop.main.add(timer, forMode: .common)
    return timer
}

func activateApp() {
    // NSApplication.activate() first appears in the macOS 14 SDK (Swift 5.9 / Xcode 15).
    // #available only checks at run time, so older SDKs need the compile-time check too.
    #if compiler(>=5.9)
    if #available(macOS 14.0, *) {
        NSApp.activate()
    } else {
        NSApp.activate(ignoringOtherApps: true)
    }
    #else
    NSApp.activate(ignoringOtherApps: true)
    #endif
}

/// A zoomed page needs more room for the same content; the screen sets the limit.
func minimumContentSize(zoom: CGFloat, on screen: NSScreen?) -> NSSize {
    let room = (screen ?? NSScreen.main)?.visibleFrame.size ?? kMinContentSize
    return NSSize(width: min(room.width, (kMinContentSize.width * max(0.7, zoom)).rounded(.up)),
                  height: min(room.height, (kMinContentSize.height * max(0.7, zoom)).rounded(.up)))
}

/// Grow a window whose content is smaller than its smallest size, keeping its top edge in place.
func growToMinimum(_ w: NSWindow, animate: Bool = false) {
    let content = w.contentRect(forFrameRect: w.frame), least = w.contentMinSize
    guard content.width < least.width || content.height < least.height else { return }
    var grown = content
    grown.size.width = max(content.width, least.width)
    grown.size.height = max(content.height, least.height)
    grown.origin.y -= grown.height - content.height
    w.setFrame(w.frameRect(forContentRect: grown), display: animate, animate: animate)
}

/// Direct children of `pid`, as listed by the kernel.
func childProcesses(of pid: pid_t) -> [pid_t] {
    guard pid > 0 else { return [] }
    var buffer = [pid_t](repeating: 0, count: 256)
    let count = buffer.withUnsafeMutableBytes { raw in
        proc_listchildpids(pid, raw.baseAddress, Int32(raw.count))
    }
    guard count > 0 else { return [] }
    return Array(buffer.prefix(min(Int(count), buffer.count))).filter { $0 > 0 }
}

/// SIGKILL a process and its process group. Process starts the backend as the leader of
/// a group of its own; `sco` children run in sessions (and groups) of their own.
func killGroup(_ pid: pid_t) {
    guard pid > 0 else { return }
    if getpgid(pid) == pid { killpg(pid, SIGKILL) } else { kill(pid, SIGKILL) }
}

// MARK: - Backend child process

final class Backend {
    enum State { case stopped, starting, ready, failed }

    private(set) var state: State = .stopped
    private(set) var generation = 0
    private(set) var port = 0
    private(set) var token = ""
    private(set) var panelURL: URL?
    private(set) var errorMessage = ""
    private(set) var pythonPath = ""
    private(set) var stderrTail: [String] = []
    private(set) var wasReady = false

    var onChange: (() -> Void)?
    var onUnexpectedExit: (() -> Void)?

    let demo: Bool
    private var process: Process?
    private var stdoutBuffer = Data()
    private var stderrBuffer = Data()
    private var readyTimer: Timer?
    private var killTimer: Timer?
    private var exitWatch: Timer?
    private var stopping = false
    private var closing = false
    private var stopWaiters: [() -> Void] = []

    init(demo: Bool) {
        self.demo = demo
    }

    var isRunning: Bool { return process?.isRunning ?? false }
    var pid: pid_t { return process?.processIdentifier ?? 0 }

    // ------------------------------------------------------------ discovery

    /// Directory that contains the `scpanel` package.
    static func backendDirectory() -> String? {
        let fm = FileManager.default
        if let override = processEnv["SCPANEL_BACKEND_DIR"], !override.isEmpty {
            let dir = (override as NSString).expandingTildeInPath
            return fm.fileExists(atPath: dir + "/scpanel/__main__.py") ? dir : nil
        }
        if let resources = Bundle.main.resourcePath {
            let dir = resources + "/backend"
            if fm.fileExists(atPath: dir + "/scpanel/__main__.py") { return dir }
        }
        return nil
    }

    /// True when /usr/bin/python3 is backed by the developer tools rather than the install stub.
    static func developerToolsPresent() -> Bool {
        let fm = FileManager.default
        var dirs: [String] = []
        if let dir = processEnv["DEVELOPER_DIR"], !dir.isEmpty { dirs.append(dir) }
        if let link = try? fm.destinationOfSymbolicLink(atPath: "/var/db/xcode_select_link") { dirs.append(link) }
        dirs.append("/Library/Developer/CommandLineTools")
        return dirs.contains { fm.isExecutableFile(atPath: ($0 as NSString).appendingPathComponent("usr/bin/python3")) }
    }

    /// Search order: SCPANEL_PYTHON, /usr/bin/python3, /opt/homebrew/bin/python3, /usr/local/bin/python3.
    /// /usr/bin/python3 without the developer tools is only a stub that asks to install them,
    /// so it is used last in that case.
    static func findPython() -> (path: String?, tried: [String]) {
        let fm = FileManager.default
        if let custom = processEnv["SCPANEL_PYTHON"], !custom.isEmpty {
            let path = (custom as NSString).expandingTildeInPath
            return (fm.isExecutableFile(atPath: path) ? path : nil, [path])
        }
        var tried: [String] = []
        var stub: String?
        for candidate in ["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"] {
            tried.append(candidate)
            guard fm.isExecutableFile(atPath: candidate) else { continue }
            if candidate == "/usr/bin/python3" && !developerToolsPresent() {
                stub = candidate
                continue
            }
            return (candidate, tried)
        }
        return (stub, tried)
    }

    // ------------------------------------------------------------ lifecycle

    func start() {
        // A restart that was still waiting for the old backend must not start a new one while quitting.
        if process != nil || closing { return }
        generation += 1
        let gen = generation
        state = .starting
        errorMessage = ""
        port = 0
        token = ""
        panelURL = nil
        wasReady = false
        stopping = false
        stdoutBuffer = Data()
        stderrBuffer = Data()
        stderrTail = []
        onChange?()

        guard let dir = Backend.backendDirectory() else {
            fail("应用包里缺少后端文件（Contents/Resources/backend/scpanel）。请重新构建并安装应用。")
            return
        }
        let found = Backend.findPython()
        guard let python = found.path else {
            fail("找不到可用的 python3（已尝试：\(found.tried.joined(separator: "、"))）。"
                 + "请安装 Xcode 命令行工具（在“终端”运行 xcode-select --install）或 Homebrew 的 python3。")
            return
        }
        pythonPath = python

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: python)
        var args = ["-m", "scpanel", "serve", "--announce", "--no-browser", "--port", "0"]
        if demo { args.append("--demo") }
        proc.arguments = args

        var env = processEnv
        env["PYTHONPATH"] = dir
        env["SCPANEL_NATIVE_NOTIFY"] = "1"
        // The package sits inside the signed bundle: never write bytecode next to it.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.removeValue(forKey: "PYTHONHOME")
        env.removeValue(forKey: "PYTHONSTARTUP")
        // Apps opened from Finder get a minimal PATH; add the usual tool locations so that
        // an `sco` installed there is found as well.
        var pathParts = (env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin").split(separator: ":").map(String.init)
        for extra in ["/opt/homebrew/bin", "/usr/local/bin"] where !pathParts.contains(extra) {
            pathParts.append(extra)
        }
        env["PATH"] = pathParts.joined(separator: ":")
        proc.environment = env
        // Run from the package directory so nothing in the user's working directory can shadow modules.
        proc.currentDirectoryURL = URL(fileURLWithPath: dir)
        proc.standardInput = FileHandle.nullDevice

        let out = Pipe()
        let err = Pipe()
        proc.standardOutput = out
        proc.standardError = err
        out.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { self?.consumeStdout(data, gen: gen) }
        }
        err.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { self?.consumeStderr(data, gen: gen) }
        }
        proc.terminationHandler = { [weak self] p in
            DispatchQueue.main.async { self?.processExited(p, gen: gen) }
        }

        do {
            try proc.run()
        } catch {
            out.fileHandleForReading.readabilityHandler = nil
            err.fileHandleForReading.readabilityHandler = nil
            fail("无法启动 \(python)：\(error.localizedDescription)")
            return
        }
        process = proc
        gChildPid = proc.processIdentifier
        logLine("backend started: pid \(proc.processIdentifier), python \(python)\(demo ? ", demo data" : "")")

        readyTimer = schedule(kReadyTimeout, repeats: false) { [weak self] in
            guard let self = self, gen == self.generation, self.state == .starting else { return }
            self.fail("后端在 \(Int(kReadyTimeout)) 秒内没有就绪。")
            self.stop(nil)
        }
    }

    /// SIGTERM, then SIGKILL after a grace period. `completion` runs once the child is gone.
    func stop(_ completion: (() -> Void)?) {
        readyTimer?.invalidate()
        readyTimer = nil
        guard let proc = process else {
            if state != .failed { state = .stopped }
            completion?()
            return
        }
        if let completion = completion { stopWaiters.append(completion) }
        if stopping { return }
        stopping = true
        let gen = generation
        if proc.isRunning {
            let pid = proc.processIdentifier
            logLine("stopping backend (pid \(pid))")
            proc.terminate()
            killTimer = schedule(kStopGrace, repeats: false) { [weak self] in
                guard let self = self, self.process === proc, proc.isRunning else { return }
                logLine("backend did not exit within \(Int(kStopGrace)) s; sending SIGKILL")
                Backend.killTree(pid)
            }
        }
        // The termination handler reaches us through the main queue, which is not drained while
        // AppKit waits in a nested run loop (for example during "terminate later"). This run-loop
        // timer notices the exit in that case too; processExited ignores the second report.
        exitWatch = schedule(0.1, repeats: true) { [weak self] in
            guard let self = self else { return }
            if !proc.isRunning { self.processExited(proc, gen: gen) }
        }
    }

    func restart() {
        logLine("restarting backend")
        stop { [weak self] in self?.start() }
    }

    /// Stop for good: used when the app quits. No restart can follow.
    func shutdown(_ completion: @escaping () -> Void) {
        closing = true
        stop(completion)
    }

    /// Last resort when the app is going away without waiting. If a stop is under way, its
    /// SIGKILL timer can no longer fire once the app is gone, so the backend is killed now.
    func terminateNow() {
        closing = true
        guard let proc = process, proc.isRunning else { return }
        if stopping {
            Backend.killTree(proc.processIdentifier)
        } else {
            proc.terminate()
        }
    }

    /// SIGKILL the backend together with the `sco` commands it is running. Those run in
    /// sessions of their own and only the backend enforces their timeouts, so they are
    /// listed before the backend goes away; afterwards they could no longer be told apart.
    static func killTree(_ pid: pid_t) {
        let children = childProcesses(of: pid)
        killGroup(pid)
        children.forEach(killGroup)
        if !children.isEmpty { logLine("also stopped \(children.count) process(es) started by the backend") }
    }

    // ------------------------------------------------------------ child output

    private func consumeStdout(_ data: Data, gen: Int) {
        guard gen == generation, !data.isEmpty else { return }
        stdoutBuffer.append(data)
        while let nl = stdoutBuffer.firstIndex(of: 0x0A) {
            let line = String(decoding: stdoutBuffer[stdoutBuffer.startIndex..<nl], as: UTF8.self)
            stdoutBuffer.removeSubrange(stdoutBuffer.startIndex...nl)
            handleStdoutLine(line)
        }
        if stdoutBuffer.count > 65536 { stdoutBuffer.removeAll() }
    }

    private func handleStdoutLine(_ raw: String) {
        let line = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard state == .starting, !line.isEmpty else { return }
        guard let data = line.data(using: .utf8),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              obj["event"] as? String == "ready"
        else {
            logLine("ignoring a non-handshake line on backend stdout (\(line.count) chars)")
            return
        }
        let p = intValue(obj["port"])
        let t = obj["token"] as? String ?? ""
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        guard (1...65535).contains(p), !t.isEmpty, t.unicodeScalars.allSatisfy({ allowed.contains($0) }) else {
            fail("后端返回的就绪信息无效。")
            stop(nil)
            return
        }
        // Always open the page with ?t=<token>: only such a load sets the session cookie and hands
        // the token to the page, which keeps it for its own API calls. The shell itself never
        // uses the cookie; it sends the token in the X-SCPanel-Token header.
        var comps = URLComponents()
        comps.scheme = "http"
        comps.host = "127.0.0.1"
        comps.port = p
        comps.path = "/"
        comps.queryItems = [URLQueryItem(name: "t", value: t)]
        port = p
        token = t
        panelURL = comps.url
        state = .ready
        wasReady = true
        readyTimer?.invalidate()
        readyTimer = nil
        logLine("backend ready on 127.0.0.1:\(p)")
        onChange?()
    }

    private func consumeStderr(_ data: Data, gen: Int) {
        guard gen == generation, !data.isEmpty else { return }
        stderrBuffer.append(data)
        while let nl = stderrBuffer.firstIndex(of: 0x0A) {
            let line = String(decoding: stderrBuffer[stderrBuffer.startIndex..<nl], as: UTF8.self)
            stderrBuffer.removeSubrange(stderrBuffer.startIndex...nl)
            appendStderrLine(line)
        }
        if stderrBuffer.count > 16384 {
            appendStderrLine(String(decoding: stderrBuffer, as: UTF8.self))
            stderrBuffer.removeAll()
        }
    }

    private func appendStderrLine(_ raw: String) {
        let line = String(raw.trimmingCharacters(in: .whitespacesAndNewlines).prefix(500))
        guard !line.isEmpty else { return }
        logLine("backend: " + line)
        stderrTail.append(line)
        if stderrTail.count > 30 { stderrTail.removeFirst(stderrTail.count - 30) }
    }

    private func processExited(_ proc: Process, gen: Int) {
        guard gen == generation, process === proc, !proc.isRunning else { return }
        let status = proc.terminationStatus
        let signaled = proc.terminationReason == .uncaughtSignal
        process = nil
        gChildPid = 0
        readyTimer?.invalidate()
        readyTimer = nil
        killTimer?.invalidate()
        killTimer = nil
        exitWatch?.invalidate()
        exitWatch = nil
        let what = signaled ? "被信号 \(status) 结束" : "退出码 \(status)"
        logLine("backend exited (\(signaled ? "signal" : "status") \(status))")
        if stopping {
            stopping = false
            if state != .failed { state = .stopped }
            let waiters = stopWaiters
            stopWaiters = []
            onChange?()
            waiters.forEach { $0() }
            return
        }
        let ready = wasReady
        // Let the pipes deliver the last lines of stderr before composing the message.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in
            guard let self = self, gen == self.generation, self.process == nil else { return }
            if self.state == .failed {
                self.onChange?()
                return
            }
            self.fail(ready ? "后端意外退出（\(what)）。" : "后端没能启动（\(what)）。")
            if ready { self.onUnexpectedExit?() }
        }
    }

    private func fail(_ message: String) {
        state = .failed
        errorMessage = message
        logLine("backend error: \(message)")
        onChange?()
    }
}

// MARK: - Notification center delegate

final class NotificationRelay: NSObject, UNUserNotificationCenterDelegate {
    var onOpen: ((_ job: String?) -> Void)?

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let open = onOpen
        let job = response.notification.request.content.userInfo["job"] as? String
        DispatchQueue.main.async { open?(job) }
        completionHandler()
    }
}

// MARK: - Application

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate, NSPopoverDelegate,
                         WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    let backend = Backend(demo: demoMode)
    let session: URLSession
    let relay = NotificationRelay()

    var statusItem: NSStatusItem?
    let statusMenu = NSMenu()
    var window: NSWindow?
    var webView: WKWebView?
    var loadedGeneration = 0
    var pendingHash: String?       // where to go once the page is there
    var lastMouseDown: NSEvent?

    let miniPopover = NSPopover()
    var miniView: WKWebView?
    var miniGeneration = 0
    var miniClosedAt = Date.distantPast
    var miniTimer: Timer?

    /// Each launch gets a new port and token, so nothing is worth keeping on disk. The window and
    /// the small view share this store, and with it the cookie that opens the panel.
    let webStore = WKWebsiteDataStore.nonPersistent()

    var summary: [String: Any]?
    var summaryFailures = 0
    var summaryInFlight = false
    var lastSummaryLine = ""

    var lastMessageId = 0          // the backend counts its messages from 1 at every start
    var messagesSince = 0          // when this backend became ready; part of the identifiers of its notifications
    var openMessages: [[String: Any]] = []   // what it would tell if it had to stop now
    var messagesInFlight = false
    var notificationsUsable = false

    var timers: [Timer] = []
    var signalSources: [DispatchSourceSignal] = []
    var activity: NSObjectProtocol?
    var downloadTargets: [ObjectIdentifier: URL] = [:]
    var terminating = false
    let appMenu = NSMenu(title: kAppName)
    var appMenuLoginItem: NSMenuItem?

    override init() {
        let cfg = URLSessionConfiguration.ephemeral
        // Talk to 127.0.0.1 directly, never through a system proxy or PAC script.
        cfg.connectionProxyDictionary = [
            kCFNetworkProxiesHTTPEnable as String: false,
            kCFNetworkProxiesHTTPSEnable as String: false,
            kCFNetworkProxiesProxyAutoConfigEnable as String: false,
            kCFNetworkProxiesSOCKSEnable as String: false,
        ]
        cfg.timeoutIntervalForRequest = 8
        cfg.timeoutIntervalForResource = 15
        cfg.urlCache = nil
        cfg.httpCookieStorage = nil
        cfg.httpShouldSetCookies = false
        cfg.waitsForConnectivity = false
        session = URLSession(configuration: cfg)
        super.init()
    }

    var appVersion: String {
        return Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
    }

    // ------------------------------------------------------------ launch / quit

    func applicationDidFinishLaunching(_ notification: Notification) {
        if handOffToRunningInstance() { return }
        let startHidden = processEnv["SCPANEL_START_HIDDEN"] == "1" || launchedAsLoginItem()

        buildMainMenu()
        setupStatusItem()
        installSignalHandlers()
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep],
                                                         reason: "实时刷新菜单栏里的算力状态")
        setupNotifications()

        backend.onChange = { [weak self] in self?.backendChanged() }
        backend.onUnexpectedExit = { [weak self] in self?.backendCrashed() }

        createWindow()
        if !startHidden { showMainWindow() }
        backend.start()

        timers.append(schedule(kSummaryInterval, repeats: true) { [weak self] in self?.fetchSummary() })
        timers.append(schedule(kEventsInterval, repeats: true) { [weak self] in self?.pollMessages() })
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil,
                                                          queue: .main) { [weak self] _ in
            schedule(3, repeats: false) { self?.fetchSummary() }
        }
        logLine("shell started (version \(appVersion)\(demoMode ? ", demo" : ""))")
    }

    /// Only one copy should run: a second launch brings the first one forward and quits.
    /// A demo copy is the exception. Handing over would show the running copy's real data
    /// instead of demo data, and demo mode has its own data directory and port anyway.
    func handOffToRunningInstance() -> Bool {
        if demoMode {
            logLine("demo mode: running next to any other copy instead of handing over")
            return false
        }
        guard let bundleID = Bundle.main.bundleIdentifier else { return false }
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
            .filter { $0.processIdentifier != getpid() }
        guard let other = others.first else { return false }
        logLine("another instance is running (pid \(other.processIdentifier)); handing over")
        if let url = other.bundleURL {
            NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration()) { _, _ in
                DispatchQueue.main.async { schedule(0, repeats: false) { NSApp.terminate(nil) } }
            }
        } else {
            schedule(0, repeats: false) { NSApp.terminate(nil) }
        }
        return true
    }

    func launchedAsLoginItem() -> Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent,
              event.eventID == AEEventID(kAEOpenApplication),
              let prop = event.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))
        else { return false }
        return prop.enumCodeValue == OSType(keyAELaunchedAsLogInItem)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard backend.isRunning else { return .terminateNow }
        if terminating { return .terminateLater }
        terminating = true
        timers.forEach { $0.invalidate() }
        window?.orderOut(nil)
        var replied = false
        let reply = {
            if replied { return }
            replied = true
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        lastWords { [weak self] in self?.backend.shutdown { reply() } }
        schedule(kStopGrace + 3, repeats: false) { reply() }
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) {
        backend.terminateNow()
        if let activity = activity { ProcessInfo.processInfo.endActivity(activity) }
        logLine("shell exiting")
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool {
        return true
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.addItem(menuItem("打开面板", #selector(openPanel(_:))))
        let refresh = menuItem("立即刷新", #selector(refreshNow(_:)))
        refresh.isEnabled = backend.state == .ready
        menu.addItem(refresh)
        let browser = menuItem("在浏览器中打开", #selector(openInBrowser(_:)))
        browser.isEnabled = backend.state == .ready
        menu.addItem(browser)
        menu.addItem(menuItem("重启后端", #selector(restartBackend(_:))))
        return menu
    }

    func installSignalHandlers() {
        // Quit cleanly (and stop the backend) on the usual termination signals.
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                logLine("received signal \(sig); quitting")
                // Leave the main-queue block first: while AppKit waits for the backend to stop it
                // runs a nested run loop, and that loop cannot drain the main queue from inside it.
                schedule(0, repeats: false) { NSApp.terminate(nil) }
            }
            source.resume()
            signalSources.append(source)
        }
        // On a crash, ask the backend to stop before the process dies. The backend also exits
        // by itself when its parent disappears.
        let onCrash: @convention(c) (Int32) -> Void = { sig in
            let pid = gChildPid
            if pid > 0 { kill(pid, SIGTERM) }
            signal(sig, SIG_DFL)
            raise(sig)
        }
        for sig in [SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT, SIGTRAP] {
            signal(sig, onCrash)
        }
        atexit {
            let pid = gChildPid
            if pid > 0 { kill(pid, SIGTERM) }
        }
    }

    // ------------------------------------------------------------ backend state

    func backendChanged() {
        switch backend.state {
        case .ready:
            summary = nil
            summaryFailures = 0
            lastMessageId = 0
            openMessages = []
            messagesSince = Int(Date().timeIntervalSince1970)
            if miniPopover.isShown { miniPopover.performClose(nil) }
            loadPanel()
            fetchSummary()
            pollMessages()
            schedule(3, repeats: false) { [weak self] in self?.fetchSummary() }
        case .failed:
            summary = nil
            showErrorPage()
        case .starting:
            summary = nil
            openMessages = []
            if loadedGeneration != backend.generation { showPlaceholder() }
        case .stopped:
            break
        }
        updateStatusDisplay()
    }

    func backendCrashed() {
        postNotification(id: "scpanel.backend.exit.\(backend.generation)", title: "\(kAppName)：后端已退出",
                         body: "菜单栏数据已停止更新。可在菜单栏图标的菜单里点“重启后端”。", job: nil)
    }

    // ------------------------------------------------------------ HTTP helpers

    func apiRequest(_ path: String, method: String = "GET", timeout: TimeInterval = 8,
                    completion: @escaping (_ json: Any?, _ status: Int, _ error: Error?) -> Void) {
        guard backend.state == .ready, let url = URL(string: "http://127.0.0.1:\(backend.port)\(path)") else {
            completion(nil, 0, nil)
            return
        }
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        req.httpMethod = method
        req.setValue(backend.token, forHTTPHeaderField: kTokenHeader)
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if method == "POST" {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = Data("{}".utf8)
        }
        session.dataTask(with: req) { data, response, error in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            var json: Any?
            if let data = data, !data.isEmpty { json = try? JSONSerialization.jsonObject(with: data) }
            DispatchQueue.main.async { completion(json, status, error) }
        }.resume()
    }

    // ------------------------------------------------------------ menu bar summary

    func fetchSummary() {
        guard backend.state == .ready, !summaryInFlight, !terminating else { return }
        summaryInFlight = true
        let gen = backend.generation
        apiRequest("/api/summary") { [weak self] json, status, error in
            guard let self = self else { return }
            self.summaryInFlight = false
            guard gen == self.backend.generation, self.backend.state == .ready else { return }
            if status == 200, let obj = json as? [String: Any] {
                let line = "\(obj["status"] as? String ?? "?") \(obj["title"] as? String ?? "") alerts \(intValue(obj["alerts"]))"
                if line != self.lastSummaryLine { logLine("summary: " + line) }
                self.lastSummaryLine = line
                self.summary = obj
                self.summaryFailures = 0
            } else {
                self.summaryFailures += 1
                if self.summaryFailures == 1 || self.summaryFailures % 10 == 0 {
                    logLine("summary request failed (HTTP \(status)\(error.map { ", " + $0.localizedDescription } ?? ""))")
                }
            }
            self.updateStatusDisplay()
        }
    }

    func setupStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = item.button {
            if let image = statusIcon() {
                image.isTemplate = true
                button.image = image
                button.imagePosition = .imageLeading
            }
            button.toolTip = kAppName
            button.target = self
            button.action = #selector(statusClicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        statusMenu.delegate = self
        statusMenu.autoenablesItems = false
        statusItem = item
        rebuildStatusMenu()
        updateStatusDisplay()
    }

    /// A click shows the small view, a right click (or one with ⌃) the menu. While there is
    /// nothing to show, every click opens the menu, which says why.
    @objc func statusClicked(_ sender: Any?) {
        guard let button = statusItem?.button else { return }
        let event = NSApp.currentEvent
        let wantsMenu = event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true
        if miniPopover.isShown {
            miniPopover.performClose(nil)
            if !wantsMenu { return }
        }
        if wantsMenu || backend.state != .ready {
            rebuildStatusMenu()
            statusMenu.popUp(positioning: nil, at: NSPoint(x: 0, y: button.bounds.maxY + 6), in: button)
            return
        }
        // The click that closes a transient popover also arrives here; it must not open it again.
        if Date().timeIntervalSince(miniClosedAt) < 0.25 { return }
        showMini(from: button)
    }

    func showMini(from button: NSStatusBarButton) {
        let wv = miniView ?? makeMini()
        if miniGeneration != backend.generation {
            miniGeneration = backend.generation
            if let url = URL(string: "http://127.0.0.1:\(backend.port)/#mini") { wv.load(URLRequest(url: url)) }
        }
        miniTimer?.invalidate()
        miniPopover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        activateApp()
        miniPopover.contentViewController?.view.window?.makeKey()
    }

    func makeMini() -> WKWebView {
        let size = NSSize(width: kMiniWidth, height: 480)
        let wv = makeWebView(NSRect(origin: .zero, size: size))
        let controller = NSViewController()
        controller.view = wv
        miniPopover.contentViewController = controller
        miniPopover.contentSize = size
        miniPopover.behavior = .transient
        miniPopover.animates = true
        miniPopover.delegate = self
        miniView = wv
        return wv
    }

    func popoverDidClose(_ notification: Notification) {
        miniClosedAt = Date()
        // The page rests while it is not on screen. After a while its process is given back.
        miniTimer = schedule(kMiniKeep, repeats: false) { [weak self] in self?.dropMini() }
    }

    func dropMini() {
        guard !miniPopover.isShown else { return }
        miniPopover.contentViewController = nil
        miniView?.configuration.userContentController.removeAllScriptMessageHandlers()
        miniView = nil
        miniGeneration = 0
    }

    /// The institute emblem drawn by make_icon, or a system symbol when the bundle lacks it.
    func statusIcon() -> NSImage? {
        if let image = NSImage(named: "StatusIcon") {
            image.accessibilityDescription = kAppName
            return image
        }
        let config = NSImage.SymbolConfiguration(pointSize: 13, weight: .regular)
        return NSImage(systemSymbolName: "chart.bar.fill", accessibilityDescription: kAppName)?
            .withSymbolConfiguration(config)
    }

    func statusTitle() -> String {
        switch backend.state {
        case .stopped, .starting:
            return "…"
        case .failed:
            return "⚠︎ 后端出错"
        case .ready:
            guard let s = summary else { return "…" }
            if summaryFailures >= 3 { return "⚠︎ 无响应" }
            if awaitingFirstRound(s) { return "…" }
            if neverCollected(s) { return "⚠︎ 采集出错" }
            let title = s["title"] as? String ?? ""
            return intValue(s["alerts"]) > 0 ? "⚠︎ " + title : title
        }
    }

    /// Collection has failed from the start (for example sco missing or not configured).
    func neverCollected(_ s: [String: Any]) -> Bool {
        return (s["status"] as? String) == "error" && (s["updated_at"] as? String ?? "").isEmpty
    }

    /// The backend answers before its first collection round is done; the counts are zero until then.
    func awaitingFirstRound(_ s: [String: Any]) -> Bool {
        let status = s["status"] as? String ?? ""
        return status != "setup" && status != "error" && (s["updated_at"] as? String ?? "").isEmpty
    }

    func updateStatusDisplay() {
        guard let button = statusItem?.button else { return }
        let font = NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        let title = statusTitle()
        button.attributedTitle = NSAttributedString(string: title.isEmpty ? "" : " " + title,
                                                    attributes: [.font: font])
        var tip = demoMode ? "\(kAppName)（演示数据）" : kAppName
        if let s = summary, backend.state == .ready {
            if let line = mineLine(s) { tip += "\n" + line }
            if let ws = s["ws"] as? [String: Any] { tip += "\n所有人：" + countsText(ws) }
        } else if backend.state == .failed {
            tip += "\n" + clip(backend.errorMessage, 80)
        }
        button.toolTip = tip
    }

    func countsText(_ d: [String: Any]) -> String {
        return "在跑 \(intValue(d["running_jobs"])) 个任务 / \(intValue(d["running_gpus"])) 张卡 · "
            + "在排队 \(intValue(d["queued_jobs"])) 个 / \(intValue(d["queued_gpus"])) 张"
    }

    /// The "mine" line. The summary carries `"mine": null` when no account name is set;
    /// zeros there would read as "none of my jobs are running".
    func mineLine(_ s: [String: Any]) -> String? {
        if let mine = s["mine"] as? [String: Any] { return "我的：" + countsText(mine) }
        if s["mine"] is NSNull { return "没有填账号，只显示所有人的" }
        return nil
    }

    func statusInfoLines() -> [String] {
        switch backend.state {
        case .stopped, .starting:
            return [demoMode ? "正在启动本地服务（演示数据）…" : "正在启动本地服务…"]
        case .failed:
            return ["后端出错：" + clip(backend.errorMessage, 48), "可以点下面的“重启后端”再试"]
        case .ready:
            break
        }
        guard let s = summary else { return ["正在读取数据…"] }
        let status = s["status"] as? String ?? ""
        var head: String
        switch status {
        case "ok": head = "数据正常"
        case "stale": head = "数据可能已过期"
        case "error": head = "取不到活跃任务"
        case "setup": head = "还没有设置工作空间"
        default: head = "状态未知"
        }
        if summaryFailures >= 3 { head = "本地服务暂时无响应" }
        if let text = s["updated_at"] as? String, !text.isEmpty, let date = ISO8601DateFormatter().date(from: text) {
            head += " · 更新于 " + clockFormatter.string(from: date)
        }
        if s["demo"] as? Bool == true { head += " · 演示数据" }
        var lines = [head]
        if status == "setup" {
            lines.append("打开面板完成首次设置")
            return lines
        }
        if awaitingFirstRound(s) && summaryFailures < 3 {
            return [demoMode ? "正在采集第一轮数据（演示数据）…" : "正在采集第一轮数据…"]
        }
        if neverCollected(s) && summaryFailures < 3 {
            return ["还没有采集到数据", "打开面板，在“设置 → 自检”里看原因"]
        }
        if let line = mineLine(s) { lines.append(line) }
        if let ws = s["ws"] as? [String: Any] { lines.append("所有人：" + countsText(ws)) }
        let alerts = intValue(s["alerts"])
        if alerts > 0 { lines.append("⚠︎ 有 \(alerts) 件事要留意，打开面板看") }
        return lines
    }

    func menuItem(_ title: String, _ action: Selector?, key: String = "",
                  modifiers: NSEvent.ModifierFlags = [.command], target: AnyObject? = nil) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.keyEquivalentModifierMask = modifiers
        item.target = target ?? self
        return item
    }

    func rebuildStatusMenu() {
        let menu = statusMenu
        menu.removeAllItems()
        for line in statusInfoLines() {
            let info = NSMenuItem(title: line, action: nil, keyEquivalent: "")
            info.isEnabled = false
            menu.addItem(info)
        }
        menu.addItem(.separator())
        let ready = backend.state == .ready
        menu.addItem(menuItem("打开面板", #selector(openPanel(_:)), key: "o"))
        let refresh = menuItem("立即刷新", #selector(refreshNow(_:)), key: "r")
        refresh.isEnabled = ready
        menu.addItem(refresh)
        let browser = menuItem("在浏览器中打开", #selector(openInBrowser(_:)), key: "b")
        browser.isEnabled = ready
        menu.addItem(browser)
        menu.addItem(.separator())
        let login = menuItem("开机自动启动", #selector(toggleLaunchAtLogin(_:)))
        login.state = loginItemState()
        menu.addItem(login)
        menu.addItem(menuItem("重启后端", #selector(restartBackend(_:))))
        menu.addItem(.separator())
        menu.addItem(menuItem("退出 \(kAppName)", #selector(quitApp(_:)), key: "q"))
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        if menu === statusMenu { rebuildStatusMenu() }
        if menu === appMenu { appMenuLoginItem?.state = loginItemState() }
    }

    // ------------------------------------------------------------ menu actions

    @objc func openPanel(_ sender: Any?) {
        showMainWindow()
    }

    @objc func refreshNow(_ sender: Any?) {
        let gen = backend.generation
        apiRequest("/api/refresh", method: "POST") { [weak self] _, status, _ in
            guard let self = self, gen == self.backend.generation else { return }
            if status != 200 { logLine("refresh request failed (HTTP \(status))") }
            schedule(2.5, repeats: false) { [weak self] in self?.fetchSummary() }
            schedule(8, repeats: false) { [weak self] in self?.fetchSummary() }
        }
    }

    /// With a one-time code instead of the token: a browser keeps the addresses that it opened.
    @objc func openInBrowser(_ sender: Any?) {
        guard backend.state == .ready else { return }
        apiRequest("/api/launch-link", method: "POST") { [weak self] json, status, _ in
            guard status == 200, let link = (json as? [String: Any])?["url"] as? String, let url = URL(string: link) else {
                logLine("no link for the browser (HTTP \(status))")
                self?.showAlert("没能在浏览器中打开", "面板没有给出链接，稍后再试一次。")
                return
            }
            NSWorkspace.shared.open(url)
        }
    }

    @objc func restartBackend(_ sender: Any?) {
        if terminating { return }
        lastWords { [weak self] in
            guard let self = self, !self.terminating else { return }
            self.summary = nil
            self.backend.restart()
            self.updateStatusDisplay()
        }
    }

    @objc func quitApp(_ sender: Any?) {
        NSApp.terminate(nil)
    }

    @objc func reloadPage(_ sender: Any?) {
        if backend.state == .ready { loadPanel(force: true) } else { webView?.reload() }
    }

    func setZoom(_ zoom: CGFloat) {
        let z = min(2.0, max(0.6, (zoom * 10).rounded() / 10))
        webView?.pageZoom = z
        UserDefaults.standard.set(Double(z), forKey: kZoomKey)
        if let w = window {
            w.contentMinSize = minimumContentSize(zoom: z, on: w.screen)
            if !w.styleMask.contains(.fullScreen) { growToMinimum(w, animate: true) }
        }
        placeTrafficLights()
    }

    @objc func zoomIn(_ sender: Any?) { setZoom((webView?.pageZoom ?? 1) + 0.1) }

    @objc func zoomOut(_ sender: Any?) { setZoom((webView?.pageZoom ?? 1) - 0.1) }

    @objc func zoomReset(_ sender: Any?) { setZoom(1) }

    @objc func showBoard(_ sender: Any?) {
        showMainWindow()
        goTo("#board")
    }

    // ------------------------------------------------------------ paper

    /// The page shown as a PDF: one sheet that is as large as the page. The page draws itself for
    /// paper when WebKit is about to print it (`beforeprint` in js/main.js): in the light theme and
    /// without the parts that only make sense on the screen.
    func makePDF(_ done: @escaping (_ pdf: Data, _ name: String) -> Void) {
        guard backend.state == .ready, sheetDone == nil, let w = window, w.isVisible, let wv = webView,
              let url = wv.url, isPanelURL(url), !wv.isLoading else {
            NSSound.beep()
            return
        }
        let measure = "[window.innerWidth, Math.max(window.innerHeight, "
            + "(document.getElementById('main') || document.body).scrollHeight + 8)]"
        wv.evaluateJavaScript(measure) { [weak self] answer, _ in
            guard let self = self, self.sheetDone == nil else { return }
            guard let size = (answer as? [NSNumber])?.map({ $0.doubleValue }), size.count == 2, size[0] > 0 else {
                self.showAlert("没能打印", "页面没有回应，再试一次。")
                return
            }
            let page = (url.fragment ?? "").prefix(while: { $0.isLetter })
            let stamp = DateFormatter()
            stamp.locale = Locale(identifier: "en_US_POSIX")
            stamp.dateFormat = "yyyyMMdd-HHmm"
            let name = "slai-\(page.isEmpty ? "overview" : String(page))-\(stamp.string(from: Date())).pdf"
            let file = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).pdf")
            let info = NSPrintInfo()
            // WebKit lays a page out 1.25 times as wide as its paper.
            info.paperSize = NSSize(width: size[0] / 1.25, height: size[1] / 1.25)
            info.topMargin = 0
            info.bottomMargin = 0
            info.leftMargin = 0
            info.rightMargin = 0
            info.isHorizontallyCentered = false
            info.isVerticallyCentered = false
            info.jobDisposition = .save
            info.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL] = file
            let op = wv.printOperation(with: info)
            op.showsPrintPanel = false
            op.showsProgressPanel = false
            op.view?.frame = NSRect(origin: .zero, size: info.paperSize)
            self.sheetDone = { [weak self] ok in
                let pdf = ok ? try? Data(contentsOf: file) : nil
                try? FileManager.default.removeItem(at: file)
                if let pdf = pdf, !pdf.isEmpty { done(pdf, name) } else { self?.showAlert("没能打印", "这一页没有画成 PDF，再试一次。") }
            }
            op.runModal(for: w, delegate: self, didRun: #selector(self.sheetPrinted(_:success:context:)), contextInfo: nil)
        }
    }

    /// Set while a page is being made into a PDF.
    var sheetDone: ((Bool) -> Void)?

    /// WebKit prints in a thread of its own, and AppKit says from there that it is done.
    @objc func sheetPrinted(_ operation: NSPrintOperation, success: Bool, context: UnsafeMutableRawPointer?) {
        DispatchQueue.main.async { [weak self] in
            let done = self?.sheetDone
            self?.sheetDone = nil
            done?(success)
        }
    }

    @objc func savePDF(_ sender: Any?) {
        makePDF { [weak self] pdf, name in
            guard let self = self, let w = self.window else { return }
            let panel = NSSavePanel()
            panel.nameFieldStringValue = name
            panel.allowedContentTypes = [.pdf]
            panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            panel.canCreateDirectories = true
            panel.beginSheetModal(for: w) { [weak self] response in
                guard response == .OK, let url = panel.url else { return }
                do { try pdf.write(to: url, options: .atomic) } catch {
                    self?.showAlert("没存成", error.localizedDescription)
                }
            }
        }
    }

    /// The panel's page is wider than it is high and has a size of its own, so it is fitted onto the paper of the printer.
    @objc func printPage(_ sender: Any?) {
        makePDF { [weak self] pdf, name in
            guard let self = self, let w = self.window, let document = PDFDocument(data: pdf),
                  let info = NSPrintInfo.shared.copy() as? NSPrintInfo else { return }
            info.orientation = .landscape
            guard let op = document.printOperation(for: info, scalingMode: .pageScaleToFit, autoRotate: true) else { return }
            op.jobTitle = String(name.dropLast(4))
            op.runModal(for: w, delegate: nil, didRun: nil, contextInfo: nil)
        }
    }

    @objc func showAbout(_ sender: Any?) {
        activateApp()
        let credits = NSAttributedString(
            string: "通过本机的 sco 命令行只读地查看 SenseCore 工作空间的运行与排队情况。\nMIT 许可证",
            attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
        NSApp.orderFrontStandardAboutPanel(options: [.applicationName: kAppName, .credits: credits])
    }

    // ------------------------------------------------------------ launch at login

    func loginItemState() -> NSControl.StateValue {
        switch SMAppService.mainApp.status {
        case .enabled: return .on
        case .requiresApproval: return .mixed
        default: return .off
        }
    }

    @objc func toggleLaunchAtLogin(_ sender: Any?) {
        let service = SMAppService.mainApp
        do {
            switch service.status {
            case .enabled:
                try service.unregister()
            case .requiresApproval:
                activateApp()
                let alert = NSAlert()
                alert.messageText = "还需要在系统设置里允许"
                alert.informativeText = "“开机自动启动”已经登记，但需要在“系统设置 → 通用 → 登录项”里允许 \(kAppName)。"
                alert.addButton(withTitle: "打开系统设置")
                alert.addButton(withTitle: "取消开机启动")
                alert.addButton(withTitle: "关闭")
                let answer = alert.runModal()
                if answer == .alertFirstButtonReturn {
                    SMAppService.openSystemSettingsLoginItems()
                } else if answer == .alertSecondButtonReturn {
                    try service.unregister()
                }
            default:
                try service.register()
                if service.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
            }
        } catch {
            showAlert("无法更改开机自动启动", error.localizedDescription)
        }
        rebuildStatusMenu()
    }

    func showAlert(_ title: String, _ text: String) {
        activateApp()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: "好")
        if let w = window, w.isVisible {
            alert.beginSheetModal(for: w, completionHandler: nil)
        } else {
            alert.runModal()
        }
    }

    // ------------------------------------------------------------ native notifications

    func setupNotifications() {
        // The notification center needs a real app bundle; a bare binary would crash here.
        guard Bundle.main.bundleIdentifier != nil, Bundle.main.bundlePath.hasSuffix(".app") else {
            logLine("not running from an app bundle; native notifications are off")
            return
        }
        if processEnv["SCPANEL_NO_NOTIFICATIONS"] == "1" {
            logLine("native notifications are off (SCPANEL_NO_NOTIFICATIONS=1)")
            return
        }
        notificationsUsable = true
        relay.onOpen = { [weak self] job in
            self?.showMainWindow()
            if let job = job, let name = job.addingPercentEncoding(withAllowedCharacters: .alphanumerics) {
                self?.goTo("#jobs?job=" + name)
            }
        }
        let center = UNUserNotificationCenter.current()
        center.delegate = relay
        center.requestAuthorization(options: [.alert, .sound]) { granted, error in
            logLine("notification permission: \(granted ? "granted" : "not granted")"
                    + (error.map { " (\($0.localizedDescription))" } ?? ""))
        }
    }

    /// The backend decides what is told, and when: it knows the settings, and it sums up what belongs together. This program only shows it.
    func pollMessages() {
        guard backend.state == .ready, !messagesInFlight, !terminating else { return }
        messagesInFlight = true
        let gen = backend.generation
        apiRequest("/api/messages?after=\(lastMessageId)") { [weak self] json, status, _ in
            guard let self = self else { return }
            self.messagesInFlight = false
            guard gen == self.backend.generation, status == 200, let answer = json as? [String: Any] else { return }
            self.take(answer)
        }
    }

    func take(_ answer: [String: Any]) {
        let messages = (answer["messages"] as? [[String: Any]] ?? []).filter { intValue($0["id"]) > lastMessageId }
        openMessages = answer["open"] as? [[String: Any]] ?? []
        guard let newest = messages.map({ intValue($0["id"]) }).max() else { return }
        lastMessageId = newest
        deliver(messages)
    }

    /// Before the backend stops: what it held back for a summary, or because a wave of reclaims was not over yet, is told now.
    func lastWords(_ done: @escaping () -> Void) {
        guard backend.state == .ready, notificationsUsable else { done(); return }
        let gen = backend.generation
        apiRequest("/api/messages?after=\(lastMessageId)", timeout: 1) { [weak self] json, status, _ in
            if let self = self, gen == self.backend.generation {
                if status == 200, let answer = json as? [String: Any] { self.take(answer) }
                for (i, m) in self.openMessages.prefix(kMaxNotificationsPerBatch).enumerated() {
                    self.postNotification(id: "scpanel.open.\(self.messagesSince).\(i)", title: m["title"] as? String ?? kAppName,
                                          body: m["body"] as? String ?? "", job: m["job"] as? String)
                }
                self.openMessages = []
            }
            done()
        }
    }

    func deliver(_ messages: [[String: Any]]) {
        logLine("\(messages.count) message(s)" + (notificationsUsable ? "" : " (not shown: notifications off)"))
        let shown = messages.count > kMaxNotificationsPerBatch ? kMaxNotificationsPerBatch - 1 : messages.count
        for m in messages.prefix(shown) {
            postNotification(id: "scpanel.message.\(messagesSince).\(intValue(m["id"]))", title: m["title"] as? String ?? kAppName,
                             body: m["body"] as? String ?? "", job: m["job"] as? String)
        }
        if messages.count > shown {
            postNotification(id: "scpanel.batch.\(messagesSince).\(intValue(messages.last?["id"]))",
                             title: "另有 \(messages.count - shown) 条", body: "打开面板的“事件”页查看全部。", job: nil)
        }
    }

    func postNotification(id: String, title: String, body: String, job: String?) {
        guard notificationsUsable else { return }
        // A demo copy can run next to the regular one and shares its notification center:
        // keep the identifiers apart so a demo event never replaces a real one.
        let identifier = demoMode ? "demo." + id : id
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            let status = settings.authorizationStatus
            guard status == .authorized || status == .provisional else { return }
            let content = UNMutableNotificationContent()
            content.title = String(title.prefix(120))
            if demoMode { content.subtitle = "演示数据" }
            content.body = String(body.prefix(400))
            content.sound = .default
            if let job = job, !job.isEmpty { content.userInfo = ["job": job] }
            let request = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)
            center.add(request) { error in
                if let error = error { logLine("notification failed: \(error.localizedDescription)") }
            }
        }
    }

    // ------------------------------------------------------------ window and web view

    /// What the page needs to know about the window, and the parts of the page that move it: an
    /// element with data-drag, or the top strip of the pages that this program shows itself.
    static let shellScript = """
    (() => {
      const post = (m) => window.webkit.messageHandlers.shell.postMessage(m);
      const root = document.documentElement;
      root.dataset.shell = 'mac';
      if (GLASS) root.dataset.glass = '1';
      window.addEventListener('mousedown', (e) => {
        if (e.button !== 0 || e.defaultPrevented || !(e.target instanceof Element)) return;
        const t = e.target.closest('[data-drag], a, button, input, select, textarea, label, [role=button], [data-nodrag]');
        if (t ? !t.hasAttribute('data-drag') : !(root.dataset.plain && e.clientY < 52)) return;
        post(e.detail === 2 ? 'zoom' : 'drag');
      });
    })();
    """

    func makeWebView(_ frame: NSRect) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = webStore
        config.applicationNameForUserAgent = "SLAIPanel/\(appVersion)"
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        let wv = WKWebView(frame: frame, configuration: config)
        // A page without a background of its own lets the material of the window show through.
        // Where WebKit no longer offers that, the page keeps its opaque colours.
        let glass = wv.responds(to: NSSelectorFromString("_setDrawsBackground:"))
        if glass { wv.setValue(false, forKey: "drawsBackground") }
        let content = wv.configuration.userContentController
        content.addUserScript(WKUserScript(
            source: AppDelegate.shellScript.replacingOccurrences(of: "GLASS", with: glass ? "true" : "false"),
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        content.add(self, name: "shell")
        wv.navigationDelegate = self
        wv.uiDelegate = self
        wv.allowsBackForwardNavigationGestures = false
        wv.allowsMagnification = true
        // isInspectable first appears in the macOS 13.3 SDK (Swift 5.8 / Xcode 14.3); as in
        // activateApp(), the compile-time check keeps older command line tools building.
        #if compiler(>=5.8)
        if #available(macOS 13.3, *), processEnv["SCPANEL_WEB_INSPECTOR"] == "1" {
            wv.isInspectable = true
        }
        #endif
        return wv
    }

    func createWindow() {
        let bounds = NSRect(x: 0, y: 0, width: 1360, height: 860)
        let wv = makeWebView(bounds)
        let zoom = UserDefaults.standard.double(forKey: kZoomKey)
        if zoom >= 0.6 && zoom <= 2 { wv.pageZoom = CGFloat(zoom) }

        let backdrop = NSVisualEffectView(frame: bounds)
        backdrop.material = .sidebar
        backdrop.blendingMode = .behindWindow
        backdrop.state = .followsWindowActiveState
        wv.autoresizingMask = [.width, .height]
        backdrop.addSubview(wv)

        // The page reaches up to the top edge and draws the bar itself. The empty toolbar gives
        // the bar its height of 52 points and puts the three window buttons in the middle of it.
        let w = NSWindow(contentRect: bounds,
                         styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        w.title = demoMode ? "\(kAppName)（演示数据）" : kAppName
        w.titleVisibility = .hidden
        w.titlebarAppearsTransparent = true
        w.titlebarSeparatorStyle = .none
        w.toolbar = NSToolbar(identifier: "SLAIPanelBar")
        w.toolbarStyle = .unified
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.contentMinSize = minimumContentSize(zoom: wv.pageZoom, on: nil)
        w.tabbingMode = .disallowed
        w.collectionBehavior.insert(.fullScreenPrimary)
        w.contentView = backdrop
        if !w.setFrameUsingName(kFrameName) { w.center() }
        // A saved frame is restored as it was, even below the minimum (for example one saved
        // by an older version).
        growToMinimum(w)
        w.setFrameAutosaveName(kFrameName)
        window = w
        webView = wv
        // A drag begins with the click that the page reports, which is over by the time the
        // report arrives.
        NSEvent.addLocalMonitorForEvents(matching: .leftMouseDown) { [weak self] event in
            self?.lastMouseDown = event
            return event
        }
        showPlaceholder()
    }

    // WKScriptMessageHandler: the few things the page asks of its window.

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let view = message.webView else { return }
        let mini = view === miniView
        if let what = message.body as? String {
            guard !mini, let w = window else { return }
            if what == "drag" {
                guard NSEvent.pressedMouseButtons & 1 == 1, let event = lastMouseDown, event.window === w,
                      !w.styleMask.contains(.fullScreen) else { return }
                w.performDrag(with: event)
            } else if what == "zoom" {
                // What a double click on a title bar does is a system setting.
                switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") {
                case "Minimize": w.performMiniaturize(nil)
                case "None": break
                default: w.performZoom(nil)
                }
            } else if what == "print" {
                printPage(nil)
            }
            return
        }
        guard let ask = message.body as? [String: Any], let url = view.url, isPanelURL(url) else { return }
        if let theme = ask["theme"] as? String {
            let appearance = theme == "light" ? NSAppearance(named: .aqua)
                : theme == "dark" ? NSAppearance(named: .darkAqua) : nil
            window?.appearance = appearance
            miniPopover.appearance = appearance
        }
        if mini, let height = ask["height"] as? NSNumber {
            let h = min(kMiniHeights.upperBound, max(kMiniHeights.lowerBound, CGFloat(truncating: height).rounded(.up)))
            if abs(miniPopover.contentSize.height - h) >= 1 {
                miniPopover.contentSize = NSSize(width: kMiniWidth, height: h)
            }
        }
        if mini, let hash = ask["open"] as? String {
            miniPopover.performClose(nil)
            showMainWindow()
            goTo(hash)
        }
    }

    /// Show a page of the panel ("#spot"). The address is only ever data for the script.
    func goTo(_ hash: String) {
        guard hash.hasPrefix("#"), hash.count <= 300 else { return }
        guard let wv = webView, let url = wv.url, isPanelURL(url), !wv.isLoading else {
            pendingHash = hash
            return
        }
        pendingHash = nil
        wv.callAsyncJavaScript("window.location.hash = to", arguments: ["to": hash], in: nil, in: .page)
    }

    /// The page keeps the corner free that the window buttons cover; with a zoomed page that is
    /// a different number of its own pixels. In full screen there are none.
    func placeTrafficLights() {
        guard let w = window, let wv = webView else { return }
        let full = w.styleMask.contains(.fullScreen)
        let zoom = wv.pageZoom > 0 ? wv.pageZoom : 1
        wv.callAsyncJavaScript("""
            const r = document.documentElement;
            r.style.setProperty('--lights-w', w + 'px');
            r.style.setProperty('--lights-h', h + 'px');
            r.toggleAttribute('data-full', full);
            """, arguments: ["w": full ? 0 : Double((88 / zoom).rounded()), "h": Double((52 / zoom).rounded()), "full": full],
            in: nil, in: .page)
    }

    func windowWillEnterFullScreen(_ notification: Notification) { window?.toolbar?.isVisible = false }

    func windowDidEnterFullScreen(_ notification: Notification) { placeTrafficLights() }

    func windowWillExitFullScreen(_ notification: Notification) { window?.toolbar?.isVisible = true }

    /// Once more: what was set on the way out does not outlast the way out.
    func windowDidExitFullScreen(_ notification: Notification) {
        window?.toolbar?.isVisible = true
        placeTrafficLights()
    }

    func showMainWindow() {
        if window == nil { createWindow() }
        if backend.state == .ready && loadedGeneration != backend.generation { loadPanel() }
        window?.makeKeyAndOrderFront(nil)
        activateApp()
    }

    func loadPanel(force: Bool = false) {
        guard backend.state == .ready, let url = backend.panelURL, let wv = webView else { return }
        if !force && loadedGeneration == backend.generation { return }
        loadedGeneration = backend.generation
        wv.load(URLRequest(url: url))
    }

    func isPanelURL(_ url: URL) -> Bool {
        guard backend.state == .ready, url.scheme == "http" else { return false }
        return (url.host == "127.0.0.1" || url.host == "localhost") && url.port == backend.port
    }

    func pageShell(_ inner: String) -> String {
        return """
        <!DOCTYPE html><html lang="zh-CN" data-plain="1"><head><meta charset="utf-8"><style>
        :root { color-scheme: light dark; }
        body { font: 14px/1.6 -apple-system, "PingFang SC", sans-serif; margin: 0; display: flex; cursor: default;
               align-items: center; justify-content: center; min-height: 100vh; background: Canvas; color: CanvasText; }
        main { max-width: 640px; padding: 32px; }
        h1 { font-size: 20px; margin: 0 0 12px; }
        p { margin: 8px 0; }
        .muted { opacity: .7; }
        pre { white-space: pre-wrap; word-break: break-all; font: 12px/1.5 ui-monospace, Menlo, monospace;
              background: rgba(127,127,127,.12); padding: 12px; border-radius: 8px; max-height: 280px; overflow: auto; }
        .spin { width: 28px; height: 28px; border: 3px solid rgba(127,127,127,.3); border-top-color: #d6418f;
                border-radius: 50%; animation: s 1s linear infinite; margin-bottom: 16px; }
        @keyframes s { to { transform: rotate(360deg); } }
        </style></head><body><main>\(inner)</main></body></html>
        """
    }

    func showPlaceholder() {
        guard let wv = webView else { return }
        loadedGeneration = 0
        let note = demoMode ? "<p class=\"muted\">演示模式：显示的是合成数据。</p>" : ""
        wv.loadHTMLString(pageShell("<div class=\"spin\"></div><h1>正在启动本地服务…</h1>"
                                    + "<p class=\"muted\">第一次启动可能需要几秒钟。</p>" + note), baseURL: nil)
    }

    func showErrorPage() {
        guard let wv = webView else { return }
        loadedGeneration = 0
        var detail = "python3：\(backend.pythonPath.isEmpty ? "（未找到）" : backend.pythonPath)"
        if !backend.stderrTail.isEmpty { detail += "\n\n" + backend.stderrTail.joined(separator: "\n") }
        let inner = """
        <h1>后端没有运行</h1>
        <p>\(htmlEscape(backend.errorMessage))</p>
        <p>可以在菜单栏图标的菜单里点“重启后端”再试一次。</p>
        <p class="muted">常见原因：本机没有可用的 python3（可在“终端”运行 xcode-select --install 安装命令行工具），
        或应用包不完整（重新运行 macos/install.sh）。</p>
        <pre>\(htmlEscape(detail))</pre>
        """
        wv.loadHTMLString(pageShell(inner), baseURL: nil)
    }

    func showLoadErrorPage(_ error: Error) {
        guard let wv = webView else { return }
        loadedGeneration = 0
        let inner = """
        <h1>打不开面板页面</h1>
        <p>\(htmlEscape(error.localizedDescription))</p>
        <p class="muted">本地服务可能刚刚重启。请用“显示 → 重新载入”（⌘R）再试，或在菜单栏菜单里点“重启后端”。</p>
        """
        wv.loadHTMLString(pageShell(inner), baseURL: nil)
    }

    // NSWindowDelegate: closing only hides the window; the app keeps running in the menu bar.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    // WKNavigationDelegate

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        if isPanelURL(url) || url.scheme == "about" {
            decisionHandler(.allow)
            return
        }
        let scheme = url.scheme?.lowercased() ?? ""
        if (scheme == "http" || scheme == "https" || scheme == "mailto")
            && (navigationAction.navigationType == .linkActivated || navigationAction.targetFrame == nil) {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposition.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url, isPanelURL(url), webView === self.webView else { return }
        logLine("panel page loaded")
        placeTrafficLights()
        if let hash = pendingHash { goTo(hash) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        handleLoadError(error, webView)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleLoadError(error, webView)
    }

    func handleLoadError(_ error: Error, _ webView: WKWebView) {
        let ns = error as NSError
        // Cancelled loads and loads turned into downloads are not failures.
        if ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled { return }
        if ns.domain == "WebKitErrorDomain" && (ns.code == 102 || ns.code == 204) { return }
        logLine("page load failed: \(ns.domain) \(ns.code)")
        if webView === miniView {
            miniGeneration = 0
            return
        }
        if backend.state == .ready { showLoadErrorPage(error) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if webView === miniView {
            miniPopover.performClose(nil)
            dropMini()
            return
        }
        logLine("web content process ended; reloading")
        if backend.state == .ready { loadPanel(force: true) }
    }

    // WKUIDelegate

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isPanelURL(url) {
                webView.load(navigationAction.request)
            } else if let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    func runPanelAlert(_ alert: NSAlert, _ done: @escaping (NSApplication.ModalResponse) -> Void) {
        if let w = window, w.isVisible {
            alert.beginSheetModal(for: w, completionHandler: done)
        } else {
            done(alert.runModal())
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = kAppName
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        runPanelAlert(alert) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = kAppName
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        runPanelAlert(alert) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = kAppName
        alert.informativeText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        runPanelAlert(alert) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // WKDownloadDelegate: exports are saved where the user chooses.

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename.isEmpty ? "scpanel-export" : suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.canCreateDirectories = true
        let key = ObjectIdentifier(download)
        let finish: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard response == .OK, let url = panel.url else {
                completionHandler(nil)
                return
            }
            // The save panel already asked before replacing an existing file.
            if FileManager.default.fileExists(atPath: url.path) { try? FileManager.default.removeItem(at: url) }
            self?.downloadTargets[key] = url
            completionHandler(url)
        }
        if let w = window, w.isVisible {
            panel.beginSheetModal(for: w, completionHandler: finish)
        } else {
            finish(panel.runModal())
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let url = downloadTargets.removeValue(forKey: ObjectIdentifier(download)) {
            logLine("export saved: \(url.lastPathComponent)")
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadTargets.removeValue(forKey: ObjectIdentifier(download))
        // Choosing "Cancel" in the save panel ends the download with this error; it is not a failure.
        let ns = error as NSError
        if ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled { return }
        showAlert("导出失败", error.localizedDescription)
    }

    // ------------------------------------------------------------ main menu

    func buildMainMenu() {
        let main = NSMenu()

        appMenu.delegate = self
        appMenu.addItem(menuItem("关于 \(kAppName)", #selector(showAbout(_:))))
        appMenu.addItem(.separator())
        let login = menuItem("开机自动启动", #selector(toggleLaunchAtLogin(_:)))
        appMenu.addItem(login)
        appMenuLoginItem = login
        appMenu.addItem(menuItem("重启后端", #selector(restartBackend(_:))))
        appMenu.addItem(.separator())
        appMenu.addItem(menuItem("隐藏 \(kAppName)", #selector(NSApplication.hide(_:)), key: "h", target: NSApp))
        appMenu.addItem(menuItem("隐藏其他", #selector(NSApplication.hideOtherApplications(_:)), key: "h",
                                 modifiers: [.command, .option], target: NSApp))
        appMenu.addItem(menuItem("全部显示", #selector(NSApplication.unhideAllApplications(_:)), target: NSApp))
        appMenu.addItem(.separator())
        appMenu.addItem(menuItem("退出 \(kAppName)", #selector(quitApp(_:)), key: "q"))
        addSubmenu(appMenu, to: main)

        let fileMenu = NSMenu(title: "文件")
        fileMenu.addItem(menuItem("把这一页存为 PDF…", #selector(savePDF(_:)), key: "s"))
        fileMenu.addItem(menuItem("打印…", #selector(printPage(_:)), key: "p"))
        addSubmenu(fileMenu, to: main)

        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(firstResponderItem("撤销", Selector(("undo:")), key: "z"))
        editMenu.addItem(firstResponderItem("重做", Selector(("redo:")), key: "z", modifiers: [.command, .shift]))
        editMenu.addItem(.separator())
        editMenu.addItem(firstResponderItem("剪切", #selector(NSText.cut(_:)), key: "x"))
        editMenu.addItem(firstResponderItem("拷贝", #selector(NSText.copy(_:)), key: "c"))
        editMenu.addItem(firstResponderItem("粘贴", #selector(NSText.paste(_:)), key: "v"))
        editMenu.addItem(firstResponderItem("全选", #selector(NSText.selectAll(_:)), key: "a"))
        addSubmenu(editMenu, to: main)

        let viewMenu = NSMenu(title: "显示")
        viewMenu.addItem(menuItem("重新载入", #selector(reloadPage(_:)), key: "r"))
        viewMenu.addItem(menuItem("立即刷新数据", #selector(refreshNow(_:)), key: "r", modifiers: [.command, .shift]))
        viewMenu.addItem(.separator())
        viewMenu.addItem(menuItem("实际大小", #selector(zoomReset(_:)), key: "0"))
        viewMenu.addItem(menuItem("放大", #selector(zoomIn(_:)), key: "="))
        viewMenu.addItem(menuItem("缩小", #selector(zoomOut(_:)), key: "-"))
        viewMenu.addItem(.separator())
        viewMenu.addItem(menuItem("大屏", #selector(showBoard(_:)), key: "d", modifiers: [.command, .shift]))
        viewMenu.addItem(menuItem("在浏览器中打开", #selector(openInBrowser(_:)), key: "b"))
        viewMenu.addItem(.separator())
        // AppKit adds an entry of its own when there is none, but with a key that many keyboards lack.
        viewMenu.addItem(firstResponderItem("进入全屏幕", #selector(NSWindow.toggleFullScreen(_:)), key: "f",
                                            modifiers: [.command, .control]))
        addSubmenu(viewMenu, to: main)

        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(firstResponderItem("最小化", #selector(NSWindow.performMiniaturize(_:)), key: "m"))
        windowMenu.addItem(firstResponderItem("缩放", #selector(NSWindow.performZoom(_:))))
        windowMenu.addItem(firstResponderItem("关闭窗口", #selector(NSWindow.performClose(_:)), key: "w"))
        windowMenu.addItem(.separator())
        windowMenu.addItem(menuItem("打开面板", #selector(openPanel(_:)), key: "1"))
        addSubmenu(windowMenu, to: main)
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = main
    }

    func firstResponderItem(_ title: String, _ action: Selector, key: String = "",
                            modifiers: NSEvent.ModifierFlags = [.command]) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.keyEquivalentModifierMask = modifiers
        return item
    }

    func addSubmenu(_ submenu: NSMenu, to main: NSMenu) {
        let holder = NSMenuItem(title: submenu.title, action: nil, keyEquivalent: "")
        holder.submenu = submenu
        main.addItem(holder)
    }
}

// MARK: - Entry point

let app = NSApplication.shared
let appDelegate = AppDelegate()
app.delegate = appDelegate
app.setActivationPolicy(.regular)
app.run()
