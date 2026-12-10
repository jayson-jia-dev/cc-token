import AppKit
import SwiftUI

// MARK: - App Delegate & Status Bar Controller

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private var statusItem: NSStatusItem?
    private let popover = NSPopover()
    private let store = QuotaStore()
    private var eventMonitor: Any?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        setupPopover()
        setupStatusItem()

        store.onStatusBarChange = { [weak self] metrics, style, isRefreshing in
            self?.updateStatusButton(metrics: metrics, style: style, isRefreshing: isRefreshing)
        }
        store.start()
    }

    func applicationWillTerminate(_ notification: Notification) {
        store.stop()
        removeEventMonitor()
    }

    private func setupPopover() {
        popover.behavior = .transient
        // Animating a content-size change while SwiftUI is laying out a tab
        // switch can crash AppKit's resize helper; keep popover geometry still.
        popover.animates = false
        popover.delegate = self

        let rootView = QuotaPopoverView(
            store: store,
            onOpenConfig: { [weak self] in
                self?.popover.performClose(nil)
                self?.store.openConfig()
            },
            onQuit: {
                NSApp.terminate(nil)
            },
            onHeightChange: { [weak self] height in
                guard height > 80 else { return }
                DispatchQueue.main.async {
                    guard let self else { return }
                    let target = NSSize(width: QuotaPopoverView.panelWidth, height: ceil(height))
                    if abs(self.popover.contentSize.height - target.height) > 1 {
                        self.popover.contentSize = target
                    }
                }
            }
        )
        let hosting = NSHostingController(rootView: rootView)
        popover.contentViewController = hosting
        popover.contentSize = NSSize(width: QuotaPopoverView.panelWidth, height: 520)
    }

    private func setupStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        if let button = item.button {
            button.target = self
            button.action = #selector(handleStatusItemClick(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
            button.imagePosition = .imageOnly
            updateStatusButton(metrics: [], style: store.menuBarStyle, isRefreshing: false)
        }
    }

    private func updateStatusButton(metrics: [MenuBarMetric], style: MenuBarStyle, isRefreshing: Bool) {
        guard let button = statusItem?.button else { return }
        button.title = ""
        button.image = MenuBarRenderer.makeStatusImage(metrics: metrics, style: style, isRefreshing: isRefreshing)
        button.toolTip = QuotaFormatter.menuBarTooltip(metrics: metrics, isRefreshing: isRefreshing)
    }

    @objc private func handleStatusItemClick(_ sender: NSStatusBarButton) {
        guard let event = NSApp.currentEvent else {
            togglePopover(sender)
            return
        }
        if event.type == .rightMouseUp || event.modifierFlags.contains(.control) {
            showContextMenu(for: sender)
        } else {
            togglePopover(sender)
        }
    }

    private func togglePopover(_ sender: NSStatusBarButton) {
        if popover.isShown {
            popover.performClose(sender)
        } else {
            store.popoverWillShow()
            NSApp.activate(ignoringOtherApps: false)
            popover.show(relativeTo: sender.bounds, of: sender, preferredEdge: .minY)
            popover.contentViewController?.view.window?.makeKey()
            installEventMonitor()
        }
    }

    private func showContextMenu(for button: NSStatusBarButton) {
        if popover.isShown { popover.performClose(nil) }
        let menu = NSMenu()
        let refreshItem = NSMenuItem(title: store.isRefreshing ? "正在刷新…" : "立即刷新额度", action: #selector(menuRefresh), keyEquivalent: "r")
        refreshItem.target = self
        refreshItem.isEnabled = !store.isRefreshing
        menu.addItem(refreshItem)

        let configItem = NSMenuItem(title: "打开配置文件…", action: #selector(menuOpenConfig), keyEquivalent: ",")
        configItem.target = self
        menu.addItem(configItem)

        menu.addItem(.separator())

        let styleHeader = NSMenuItem(title: "菜单栏样式", action: nil, keyEquivalent: "")
        styleHeader.isEnabled = false
        menu.addItem(styleHeader)

        for style in MenuBarStyle.allCases {
            let item = NSMenuItem(title: style.displayName, action: #selector(menuSelectStyle(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = style.rawValue
            item.state = (store.menuBarStyle == style) ? .on : .off
            menu.addItem(item)
        }

        menu.addItem(.separator())

        let quitItem = NSMenuItem(title: "退出 CCQuota", action: #selector(menuQuit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem?.menu = menu
        button.performClick(nil)
        statusItem?.menu = nil
    }

    @objc private func menuRefresh() { store.manualRefresh() }
    @objc private func menuOpenConfig() { store.openConfig() }
    @objc private func menuQuit() { NSApp.terminate(nil) }
    @objc private func menuSelectStyle(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let style = MenuBarStyle(rawValue: raw) else { return }
        store.menuBarStyle = style
    }

    func popoverDidClose(_ notification: Notification) {
        store.popoverDidClose()
        removeEventMonitor()
    }

    private func installEventMonitor() {
        removeEventMonitor()
        eventMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            if let self, self.popover.isShown {
                self.popover.performClose(nil)
            }
        }
    }

    private func removeEventMonitor() {
        if let monitor = eventMonitor {
            NSEvent.removeMonitor(monitor)
            eventMonitor = nil
        }
    }
}

// MARK: - Offscreen Retina Snapshot Renderer (Visual Verification)

private struct SnapshotBackdrop<Content: View>: View {
    let colorScheme: ColorScheme
    let content: Content

    var body: some View {
        let isDark = colorScheme == .dark
        ZStack {
            LinearGradient(
                colors: isDark
                    ? [Color(red: 0.08, green: 0.09, blue: 0.12), Color(red: 0.11, green: 0.12, blue: 0.16)]
                    : [Color(red: 0.89, green: 0.91, blue: 0.95), Color(red: 0.94, green: 0.95, blue: 0.98)],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            content
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(isDark
                              ? Color(red: 0.135, green: 0.14, blue: 0.16).opacity(0.96)
                              : Color(red: 0.965, green: 0.97, blue: 0.98).opacity(0.96))
                )
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .strokeBorder(isDark ? Color.white.opacity(0.14) : Color.black.opacity(0.10), lineWidth: 0.75)
                )
                .shadow(color: Color.black.opacity(isDark ? 0.55 : 0.18), radius: 22, x: 0, y: 10)
                .padding(24)
        }
        .environment(\.colorScheme, colorScheme)
    }
}

private func runSnapshotMode(args: [String]) -> Int32 {
    func argValue(_ flag: String) -> String? {
        guard let idx = args.firstIndex(of: flag), idx + 1 < args.count else { return nil }
        return args[idx + 1]
    }

    guard let outputPath = argValue("--snapshot") else {
        fputs("Missing output path after --snapshot\n", stderr)
        return 2
    }
    let appearanceName = (argValue("--appearance") ?? "dark").lowercased()
    let isDark = appearanceName != "light"
    let expandAll = args.contains("--expand-all")
    let expandOpenAI = args.contains("--expand-openai")
    let isRefreshing = args.contains("--refreshing")
    let nowDate: Date = {
        if let raw = argValue("--now"), let ts = Double(raw) {
            return Date(timeIntervalSince1970: ts)
        }
        return Date()
    }()

    let payload: QuotaPayload
    if let fixturePath = argValue("--fixture") {
        do {
            let data = try Data(contentsOf: URL(fileURLWithPath: fixturePath))
            payload = try JSONDecoder().decode(QuotaPayload.self, from: data)
        } catch {
            fputs("Failed to read/decode fixture: \(error)\n", stderr)
            return 1
        }
    } else {
        let sem = DispatchSemaphore(value: 0)
        var fetched: Result<QuotaPayload, RunnerError> = .failure(.invalidJSON)
        ScriptRunner().fetch(mode: .cachedOnly) { res in
            fetched = res
            sem.signal()
        }
        sem.wait()
        switch fetched {
        case .success(let p): payload = p
        case .failure(let err):
            fputs("Failed to fetch cached snapshot data: \(err.userMessage)\n", stderr)
            return 1
        }
    }

    let fixtureUsage: UsagePayload? = {
        guard let path = argValue("--usage-fixture") else { return nil }
        do {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            return try JSONDecoder().decode(UsagePayload.self, from: data)
        } catch {
            fputs("Failed to read usage fixture: \(error)\n", stderr)
            return nil
        }
    }()

    let store = QuotaStore(fixturePayload: payload, now: nowDate, isRefreshing: isRefreshing,
                           fixtureUsage: fixtureUsage)
    let sections = store.sections
    var expanded: Set<String> = []
    if expandOpenAI || expandAll {
        sections.openAICosts.forEach { expanded.insert($0.id) }
    }
    if expandAll {
        sections.subscriptionGroups.forEach { expanded.insert($0.id) }
        sections.geminiAccounts.forEach { expanded.insert($0.id) }
    }

    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)

    let nsAppearance = NSAppearance(named: isDark ? .darkAqua : .aqua)
    let panel = QuotaPopoverView(
        store: store,
        initialExpandedIDs: expanded,
        initialTab: fixtureUsage == nil ? .quota : .usage,
        onOpenConfig: {},
        onQuit: {}
    )
    let wrapped = SnapshotBackdrop(
        colorScheme: isDark ? .dark : .light,
        content: panel
    )
    let hosting = NSHostingView(rootView: wrapped)
    hosting.appearance = nsAppearance

    let fitting = hosting.fittingSize
    let size = NSSize(width: ceil(fitting.width), height: ceil(fitting.height))
    hosting.frame = NSRect(origin: .zero, size: size)

    let window = NSWindow(
        contentRect: NSRect(origin: .zero, size: size),
        styleMask: [.borderless],
        backing: .buffered,
        defer: false
    )
    window.appearance = nsAppearance
    window.isOpaque = false
    window.backgroundColor = .clear
    window.contentView = hosting
    window.layoutIfNeeded()
    hosting.layoutSubtreeIfNeeded()

    // Render at @2x Retina resolution using CoreGraphics bitmap context.
    let scale: CGFloat = 2.0
    let pixelW = Int(size.width * scale)
    let pixelH = Int(size.height * scale)
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: pixelW,
        pixelsHigh: pixelH,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else {
        fputs("Failed to allocate bitmap rep\n", stderr)
        return 1
    }
    rep.size = size
    NSGraphicsContext.saveGraphicsState()
    if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
        NSGraphicsContext.current = ctx
        hosting.displayIgnoringOpacity(hosting.bounds, in: ctx)
    }
    NSGraphicsContext.restoreGraphicsState()

    guard let png = rep.representation(using: .png, properties: [:]) else {
        fputs("Failed to encode PNG\n", stderr)
        return 1
    }
    do {
        let url = URL(fileURLWithPath: outputPath)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
        print("Snapshot written: \(outputPath) (\(Int(size.width))x\(Int(size.height))pt @2x)")
        return 0
    } catch {
        fputs("Failed to write snapshot: \(error)\n", stderr)
        return 1
    }
}

// MARK: - Menu Bar Style Preview Snapshot

private func runMenuBarSnapshotMode(args: [String]) -> Int32 {
    guard let idx = args.firstIndex(of: "--snapshot-menubar"), idx + 1 < args.count else {
        fputs("Missing output path after --snapshot-menubar\n", stderr)
        return 2
    }
    let outputPath = args[idx + 1]
    let sem = DispatchSemaphore(value: 0)
    var fetched: Result<QuotaPayload, RunnerError> = .failure(.invalidJSON)
    ScriptRunner().fetch(mode: .cachedOnly) { res in
        fetched = res
        sem.signal()
    }
    sem.wait()
    let sources: [QuotaSource]
    if case .success(let p) = fetched {
        sources = p.sources
    } else {
        fputs("Failed to fetch cached data for menubar snapshot\n", stderr)
        return 1
    }
    let metrics = QuotaFormatter.menuBarMetrics(sources: sources, now: Date())

    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)

    let canvasSize = NSSize(width: 420, height: 226)
    let scale: CGFloat = 2.0
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: Int(canvasSize.width * scale),
        pixelsHigh: Int(canvasSize.height * scale),
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else { return 1 }
    rep.size = canvasSize

    NSGraphicsContext.saveGraphicsState()
    if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
        NSGraphicsContext.current = ctx
        let rows: [(String, MenuBarStyle)] = [
            ("双行四指标 (默认)", .compactGrid),
            ("极简水位柱", .miniBars),
            ("单行精简", .singleLine)
        ]
        // Top half: Dark menu bar strip; Bottom half: Light menu bar strip.
        let modes: [(Bool, CGFloat)] = [(true, 113), (false, 0)]
        for (isDark, baseY) in modes {
            let bg = isDark ? NSColor(srgbRed: 0.12, green: 0.13, blue: 0.15, alpha: 1) : NSColor(srgbRed: 0.93, green: 0.94, blue: 0.96, alpha: 1)
            bg.setFill()
            NSRect(x: 0, y: baseY, width: canvasSize.width, height: 113).fill()

            let appearance = NSAppearance(named: isDark ? .darkAqua : .aqua)!
            appearance.performAsCurrentDrawingAppearance {
                let headerText = NSAttributedString(
                    string: isDark ? "DARK MENU BAR" : "LIGHT MENU BAR",
                    attributes: [.font: NSFont.systemFont(ofSize: 9, weight: .semibold), .foregroundColor: NSColor.secondaryLabelColor]
                )
                headerText.draw(at: NSPoint(x: 16, y: baseY + 95))

                for (rIdx, pair) in rows.enumerated() {
                    let rowY = baseY + 66 - CGFloat(rIdx) * 28
                    let label = NSAttributedString(
                        string: pair.0,
                        attributes: [.font: NSFont.systemFont(ofSize: 11, weight: .medium), .foregroundColor: NSColor.secondaryLabelColor]
                    )
                    label.draw(at: NSPoint(x: 16, y: rowY + 4))

                    let img = MenuBarRenderer.makeStatusImage(metrics: metrics, style: pair.1, isRefreshing: false)
                    let pillRect = NSRect(x: 145, y: rowY, width: img.size.width + 14, height: 22)
                    let pillBg = isDark ? NSColor.white.withAlphaComponent(0.08) : NSColor.black.withAlphaComponent(0.06)
                    pillBg.setFill()
                    NSBezierPath(roundedRect: pillRect, xRadius: 5, yRadius: 5).fill()
                    img.draw(at: NSPoint(x: pillRect.minX + 7, y: rowY), from: .zero, operation: .sourceOver, fraction: 1.0)
                }
            }
        }
    }
    NSGraphicsContext.restoreGraphicsState()

    guard let png = rep.representation(using: .png, properties: [:]) else { return 1 }
    do {
        let url = URL(fileURLWithPath: outputPath)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
        print("Menubar snapshot written: \(outputPath)")
        return 0
    } catch {
        fputs("Failed to write menubar snapshot: \(error)\n", stderr)
        return 1
    }
}

// MARK: - Entry Point

@main
struct CCQuotaEntry {
    static func main() {
        let cliArgs = CommandLine.arguments
        if cliArgs.contains("--snapshot") {
            exit(runSnapshotMode(args: cliArgs))
        }
        if cliArgs.contains("--snapshot-menubar") {
            exit(runMenuBarSnapshotMode(args: cliArgs))
        }

        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
