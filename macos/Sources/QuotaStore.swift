import AppKit
import Combine
import Darwin
import Foundation

/// Resolves the current macOS user's real home directory from the system user database
/// so launching CCQuota.app from an isolated profile shell (overridden $HOME) never breaks config discovery.
private func realUserHomeDirectory() -> URL {
    if let pw = getpwuid(getuid()), let dir = pw.pointee.pw_dir {
        let path = String(cString: dir)
        if !path.isEmpty {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
    }
    return FileManager.default.homeDirectoryForCurrentUser
}

final class QuotaStore: ObservableObject {
    @Published private(set) var sources: [QuotaSource] = []
    @Published private(set) var version: String = ""
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var loadError: String? = nil
    @Published private(set) var usage: UsagePayload? = nil
    @Published private(set) var usageError: String? = nil
    @Published private(set) var isLoadingUsage: Bool = false
    @Published private(set) var now: Date = Date()
    @Published var menuBarStyle: MenuBarStyle {
        didSet {
            UserDefaults.standard.set(menuBarStyle.rawValue, forKey: Self.menuBarStyleKey)
            onStatusBarChange?(menuBarMetrics, menuBarStyle, isRefreshing)
        }
    }

    var onStatusBarChange: (([MenuBarMetric], MenuBarStyle, Bool) -> Void)?

    private static let menuBarStyleKey = "CCQuota.menuBarStyle"

    private let runner: ScriptRunner
    private let configFileURL: URL
    private let cacheFileURL: URL
    private let usageCacheURL: URL
    private var lastCacheMtime: Date?
    private var scheduledTimer: Timer?
    private var countdownTimer: Timer?
    private var activeRequestID: UUID?
    private var activeMode: FetchMode?
    private var usageRequestID: UUID?
    private var lastUsageFetch: Date?
    private var usageTimer: Timer?

    enum FetchMode {
        case cachedOnly
        case scheduled
        case manual
    }

    init(
        runner: ScriptRunner = ScriptRunner(),
        configFileURL: URL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/config.json"),
        cacheFileURL: URL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/quota-cache.json")
    ) {
        self.runner = runner
        self.configFileURL = configFileURL
        self.cacheFileURL = cacheFileURL
        self.usageCacheURL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/usage-snapshot.json")
        if let raw = UserDefaults.standard.string(forKey: Self.menuBarStyleKey),
           let saved = MenuBarStyle(rawValue: raw) {
            self.menuBarStyle = saved
        } else {
            self.menuBarStyle = .compactGrid
        }
    }

    /// Convenience initializer for offscreen snapshot previews and unit tests.
    init(fixturePayload: QuotaPayload, now: Date = Date(), isRefreshing: Bool = false,
         loadError: String? = nil, fixtureUsage: UsagePayload? = nil) {
        self.runner = ScriptRunner()
        self.configFileURL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/config.json")
        self.cacheFileURL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/quota-cache.json")
        self.usageCacheURL = realUserHomeDirectory().appendingPathComponent(".config/cc-token/usage-snapshot.json")
        self.menuBarStyle = .compactGrid
        self.sources = fixturePayload.sources
        self.version = fixturePayload.version
        self.now = now
        self.isRefreshing = isRefreshing
        self.loadError = loadError
        self.usage = fixtureUsage
        self.lastUsageFetch = fixtureUsage == nil ? nil : now
    }

    var sections: DashboardSections {
        QuotaFormatter.buildSections(from: sources)
    }

    var syncSummary: GlobalSyncSummary {
        QuotaFormatter.globalSyncSummary(sources: sources, isRefreshing: isRefreshing, loadError: loadError, now: now)
    }

    var headline: String {
        QuotaFormatter.menuBarHeadline(sources: sources, now: now)
    }

    var menuBarMetrics: [MenuBarMetric] {
        QuotaFormatter.menuBarMetrics(sources: sources, now: now)
    }

    func start() {
        loadCached()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
            self?.runScheduledCheck()
        }
        scheduledTimer?.invalidate()
        scheduledTimer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in
            self?.runScheduledCheck()
        }
        scheduledTimer?.tolerance = 15
        usageTimer?.invalidate()
        usageTimer = Timer.scheduledTimer(withTimeInterval: 600, repeats: true) { [weak self] _ in
            guard let self, self.usage != nil else { return }
            self.loadUsage(force: true)
        }
        usageTimer?.tolerance = 30
    }

    func stop() {
        scheduledTimer?.invalidate()
        scheduledTimer = nil
        usageTimer?.invalidate()
        usageTimer = nil
        stopCountdownTicker()
    }

    func popoverWillShow() {
        now = Date()
        startCountdownTicker()
        if let mtime = currentCacheMtime(), mtime != lastCacheMtime, !isRefreshing {
            loadCached()
        }
    }

    func loadUsage(force: Bool = false) {
        if usage == nil, let data = try? Data(contentsOf: usageCacheURL),
           let cached = try? JSONDecoder().decode(UsagePayload.self, from: data),
           cached.generatedAt > 0 {
            usage = cached
            lastUsageFetch = Date(timeIntervalSince1970: cached.generatedAt)
        }
        if isLoadingUsage { return }
        if !force, usage != nil, let last = lastUsageFetch, Date().timeIntervalSince(last) < 600 {
            return
        }
        let requestID = UUID()
        usageRequestID = requestID
        isLoadingUsage = true
        runner.fetchUsage { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.usageRequestID == requestID else { return }
                self.isLoadingUsage = false
                switch result {
                case .success(let payload):
                    self.usage = payload
                    self.usageError = nil
                    self.lastUsageFetch = Date()
                case .failure(let error):
                    self.usageError = error.usageMessage
                }
            }
        }
    }

    func popoverDidClose() {
        stopCountdownTicker()
    }

    func loadCached() {
        execute(mode: .cachedOnly)
    }

    func runScheduledCheck() {
        execute(mode: .scheduled)
    }

    func manualRefresh() {
        guard !isRefreshing else { return }
        execute(mode: .manual)
    }

    func openConfig() {
        let dir = configFileURL.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: configFileURL.path) {
            let empty = "{\"balance_endpoints\": [], \"codex_homes\": [], \"kimi\": {}, \"gemini\": {}}\n"
            FileManager.default.createFile(
                atPath: configFileURL.path,
                contents: empty.data(using: .utf8),
                attributes: [.posixPermissions: 0o600]
            )
        }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        proc.arguments = ["-t", configFileURL.path]
        try? proc.run()
    }

    private func startCountdownTicker() {
        countdownTimer?.invalidate()
        countdownTimer = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.now = Date()
            self.onStatusBarChange?(self.menuBarMetrics, self.menuBarStyle, self.isRefreshing)
        }
        countdownTimer?.tolerance = 5
    }

    private func stopCountdownTicker() {
        countdownTimer?.invalidate()
        countdownTimer = nil
    }

    private func currentCacheMtime() -> Date? {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: cacheFileURL.path) else {
            return nil
        }
        return attrs[.modificationDate] as? Date
    }

    private func execute(mode: FetchMode) {
        if mode == .manual && isRefreshing { return }
        if activeMode == .manual && mode != .manual { return }
        if activeMode == mode { return }

        let requestID = UUID()
        activeRequestID = requestID
        activeMode = mode
        if mode == .manual {
            isRefreshing = true
            onStatusBarChange?(menuBarMetrics, menuBarStyle, true)
        }

        runner.fetch(mode: mode) { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                let isCurrent = (self.activeRequestID == requestID)
                if isCurrent {
                    self.activeRequestID = nil
                    self.activeMode = nil
                }
                if mode == .manual {
                    self.isRefreshing = false
                }
                // Discard stale cached/scheduled completion if a newer manual refresh superseded it.
                guard isCurrent || mode == .manual else { return }
                self.now = Date()
                switch result {
                case .success(let payload):
                    self.sources = payload.sources
                    self.version = payload.version
                    self.loadError = nil
                    self.lastCacheMtime = self.currentCacheMtime()
                case .failure(let err):
                    self.loadError = err.userMessage
                }
                self.onStatusBarChange?(self.menuBarMetrics, self.menuBarStyle, self.isRefreshing)
            }
        }
    }
}

// MARK: - Subprocess Runner

enum RunnerError: Error {
    case scriptNotFound
    case launchFailed
    case timedOut
    case nonZeroExit
    case invalidJSON

    var userMessage: String {
        switch self {
        case .scriptNotFound: return "未找到 cc-token.5m.py 数据脚本"
        case .launchFailed: return "无法启动 Python 数据引擎"
        case .timedOut: return "查询超时"
        case .nonZeroExit: return "额度引擎读取失败"
        case .invalidJSON: return "额度数据格式异常"
        }
    }

    var usageMessage: String {
        switch self {
        case .scriptNotFound: return "未找到 cc-token.5m.py 数据脚本"
        case .launchFailed: return "无法启动 Python 数据引擎"
        case .timedOut: return "首次用量扫描超时"
        case .nonZeroExit: return "用量扫描失败"
        case .invalidJSON: return "用量数据格式异常"
        }
    }
}

final class ScriptRunner {
    private let queue = DispatchQueue(label: "com.cc-token.quota-runner", qos: .userInitiated)
    private let usageQueue = DispatchQueue(label: "com.cc-token.usage-runner", qos: .utility)
    private let scriptOverride: String?

    init(scriptOverride: String? = nil) {
        self.scriptOverride = scriptOverride
    }

    func resolveScriptPath() -> String? {
        let fm = FileManager.default
        if let override = scriptOverride, !override.isEmpty, fm.fileExists(atPath: override) {
            return override
        }
        if let envPath = ProcessInfo.processInfo.environment["CC_TOKEN_SCRIPT"],
           !envPath.isEmpty, fm.fileExists(atPath: envPath) {
            return envPath
        }
        let home = realUserHomeDirectory().path
        var candidates: [String] = []
        if let resourceURL = Bundle.main.resourceURL {
            candidates.append(resourceURL.appendingPathComponent("cc-token.5m.py").path)
        }
        let execDir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
        candidates.append(execDir.appendingPathComponent("cc-token.5m.py").path)
        candidates.append(execDir.appendingPathComponent("../cc-token.5m.py").standardizedFileURL.path)
        candidates.append(execDir.appendingPathComponent("../../cc-token.5m.py").standardizedFileURL.path)
        candidates.append(home + "/Library/Application Support/SwiftBar/plugins/cc-token.5m.py")
        candidates.append(home + "/.local/share/cc-token/cc-token.5m.py")

        return candidates.first { fm.fileExists(atPath: $0) }
    }

    func resolvePythonPath() -> String {
        let fm = FileManager.default
        for path in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"] {
            if fm.isExecutableFile(atPath: path) {
                return path
            }
        }
        return "/usr/bin/env"
    }

    func fetch(mode: QuotaStore.FetchMode, completion: @escaping (Result<QuotaPayload, RunnerError>) -> Void) {
        queue.async { [self] in
            guard let scriptPath = resolveScriptPath() else {
                completion(.failure(.scriptNotFound))
                return
            }

            let python = resolvePythonPath()
            var args: [String] = python == "/usr/bin/env" ? ["python3", scriptPath, "--json"] : [scriptPath, "--json"]
            if mode == .manual {
                args.append("--refresh")
            }

            var env = ProcessInfo.processInfo.environment
            let realHome = realUserHomeDirectory().path
            env["HOME"] = realHome
            for key in Array(env.keys) where key.hasPrefix("ANTIGRAVITY_") {
                env.removeValue(forKey: key)
            }
            // Ensure Homebrew/local tools (e.g. agy, curl) are visible even when launched from Finder/LaunchServices.
            let extraPaths = [
                realHome + "/.local/bin",
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                "/bin"
            ]
            let existingPath = env["PATH"] ?? ""
            let mergedPath = (extraPaths + existingPath.split(separator: ":").map(String.init))
                .reduce(into: [String]()) { acc, item in
                    if !item.isEmpty && !acc.contains(item) { acc.append(item) }
                }
                .joined(separator: ":")
            env["PATH"] = mergedPath

            switch mode {
            case .cachedOnly:
                env["SWIFTBAR_PLUGIN_REFRESH_REASON"] = "RefreshAllMenu"
            case .scheduled, .manual:
                env.removeValue(forKey: "SWIFTBAR_PLUGIN_REFRESH_REASON")
            }

            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = args
            process.environment = env

            let stdoutPipe = Pipe()
            let stderrPipe = Pipe()
            process.standardOutput = stdoutPipe
            process.standardError = stderrPipe
            process.standardInput = FileHandle.nullDevice

            let timeoutSeconds: TimeInterval = (mode == .manual) ? 45.0 : 18.0
            let timedOutLock = NSLock()
            var didTimeout = false

            let timer = DispatchSource.makeTimerSource(queue: DispatchQueue.global(qos: .utility))
            timer.schedule(deadline: .now() + timeoutSeconds)
            timer.setEventHandler {
                timedOutLock.lock()
                didTimeout = true
                timedOutLock.unlock()
                if process.isRunning {
                    let pid = process.processIdentifier
                    process.terminate()
                    // Escalate to SIGKILL if Python ignores SIGTERM or stalls on a child syscall.
                    DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.5) {
                        if process.isRunning && pid > 0 {
                            kill(pid, SIGKILL)
                        }
                    }
                }
            }

            do {
                try process.run()
            } catch {
                completion(.failure(.launchFailed))
                return
            }

            timer.resume()

            // Drain stdout & stderr concurrently to prevent pipe buffer deadlocks.
            let readGroup = DispatchGroup()
            var outData = Data()

            readGroup.enter()
            DispatchQueue.global(qos: .userInitiated).async {
                outData = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                readGroup.leave()
            }
            readGroup.enter()
            DispatchQueue.global(qos: .utility).async {
                _ = stderrPipe.fileHandleForReading.readDataToEndOfFile()
                readGroup.leave()
            }

            process.waitUntilExit()
            timer.cancel()

            timedOutLock.lock()
            let wasTimedOut = didTimeout
            timedOutLock.unlock()

            if wasTimedOut {
                // Bounded wait prevents hanging if a grandchild inherited pipe descriptors.
                _ = readGroup.wait(timeout: .now() + 1.0)
                try? stdoutPipe.fileHandleForReading.close()
                try? stderrPipe.fileHandleForReading.close()
                completion(.failure(.timedOut))
                return
            }

            readGroup.wait()
            guard process.terminationStatus == 0 else {
                completion(.failure(.nonZeroExit))
                return
            }
            do {
                let payload = try JSONDecoder().decode(QuotaPayload.self, from: outData)
                completion(.success(payload))
            } catch {
                completion(.failure(.invalidJSON))
            }
        }
    }

    func fetchUsage(completion: @escaping (Result<UsagePayload, RunnerError>) -> Void) {
        usageQueue.async { [self] in
            guard let scriptPath = resolveScriptPath() else {
                completion(.failure(.scriptNotFound))
                return
            }

            let python = resolvePythonPath()
            let args: [String] = python == "/usr/bin/env" ? ["python3", scriptPath, "--usage-json"] : [scriptPath, "--usage-json"]

            var env = ProcessInfo.processInfo.environment
            let realHome = realUserHomeDirectory().path
            env["HOME"] = realHome
            for key in Array(env.keys) where key.hasPrefix("ANTIGRAVITY_") {
                env.removeValue(forKey: key)
            }
            let extraPaths = [
                realHome + "/.local/bin",
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                "/bin"
            ]
            let existingPath = env["PATH"] ?? ""
            let mergedPath = (extraPaths + existingPath.split(separator: ":").map(String.init))
                .reduce(into: [String]()) { acc, item in
                    if !item.isEmpty && !acc.contains(item) { acc.append(item) }
                }
                .joined(separator: ":")
            env["PATH"] = mergedPath
            env.removeValue(forKey: "SWIFTBAR_PLUGIN_REFRESH_REASON")

            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = args
            process.environment = env

            let stdoutPipe = Pipe()
            let stderrPipe = Pipe()
            process.standardOutput = stdoutPipe
            process.standardError = stderrPipe
            process.standardInput = FileHandle.nullDevice

            // The first scan may read tens of GB of local session logs.
            let timeoutSeconds: TimeInterval = 600.0
            let timedOutLock = NSLock()
            var didTimeout = false

            let timer = DispatchSource.makeTimerSource(queue: DispatchQueue.global(qos: .utility))
            timer.schedule(deadline: .now() + timeoutSeconds)
            timer.setEventHandler {
                timedOutLock.lock()
                didTimeout = true
                timedOutLock.unlock()
                if process.isRunning {
                    let pid = process.processIdentifier
                    process.terminate()
                    DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.5) {
                        if process.isRunning && pid > 0 {
                            kill(pid, SIGKILL)
                        }
                    }
                }
            }

            do {
                try process.run()
            } catch {
                completion(.failure(.launchFailed))
                return
            }

            timer.resume()

            let readGroup = DispatchGroup()
            var outData = Data()

            readGroup.enter()
            DispatchQueue.global(qos: .utility).async {
                outData = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
                readGroup.leave()
            }
            readGroup.enter()
            DispatchQueue.global(qos: .utility).async {
                _ = stderrPipe.fileHandleForReading.readDataToEndOfFile()
                readGroup.leave()
            }

            process.waitUntilExit()
            timer.cancel()

            timedOutLock.lock()
            let wasTimedOut = didTimeout
            timedOutLock.unlock()

            if wasTimedOut {
                _ = readGroup.wait(timeout: .now() + 1.0)
                try? stdoutPipe.fileHandleForReading.close()
                try? stderrPipe.fileHandleForReading.close()
                completion(.failure(.timedOut))
                return
            }

            readGroup.wait()
            guard process.terminationStatus == 0 else {
                completion(.failure(.nonZeroExit))
                return
            }
            do {
                let payload = try JSONDecoder().decode(UsagePayload.self, from: outData)
                completion(.success(payload))
            } catch {
                completion(.failure(.invalidJSON))
            }
        }
    }
}
