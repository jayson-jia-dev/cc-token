import Foundation

// MARK: - Wire Models (matching cc-token.5m.py --json)

struct QuotaPayload: Codable, Equatable {
    let version: String
    let sources: [QuotaSource]
}

struct QuotaWindow: Codable, Equatable {
    let name: String
    let remaining: Double
    let reset: Double?
    let headline: Bool?
    let count: Double?
    let limit: Double?

    var isHeadline: Bool { headline ?? true }

    func isExpired(at now: Date) -> Bool {
        guard let reset else { return false }
        return reset <= now.timeIntervalSince1970
    }
}

struct QuotaProductUsage: Codable, Equatable {
    let name: String
    let usedPercent: Double

    enum CodingKeys: String, CodingKey {
        case name
        case usedPercent = "used_percent"
    }
}

struct QuotaSource: Codable, Equatable {
    let kind: String
    let title: String
    let account: String?
    let accountGroup: String?
    let workspace: String?
    let plan: String?
    let windows: [QuotaWindow]?
    let products: [QuotaProductUsage]?
    let remaining: Double?
    let limit: Double?
    let unit: String?
    let spent: Double?
    let period: String?
    let expires: Double?
    let stopAtRemainingUSD: Double?
    let grantDay: Double?
    let monthlyCreditUSD: Double?
    let queryStopped: String?
    let credits: Double?
    let creditNote: String?
    let error: String?
    let stale: Bool?
    let cached: Bool?
    let paused: Bool?
    let refreshing: Bool?
    let cacheError: Bool?
    let fetchedAt: Double?
    let daily: [[Double]]?

    enum CodingKeys: String, CodingKey {
        case kind, title, account, workspace, plan, windows, products
        case remaining, limit, unit, spent, period, expires
        case credits, error, stale, cached, paused, refreshing, daily
        case accountGroup = "account_group"
        case stopAtRemainingUSD = "stop_at_remaining_usd"
        case grantDay = "grant_day"
        case monthlyCreditUSD = "monthly_credit_usd"
        case queryStopped = "query_stopped"
        case creditNote = "credit_note"
        case cacheError = "cache_error"
        case fetchedAt = "fetched_at"
    }

    var safeWindows: [QuotaWindow] { windows ?? [] }
    var safeProducts: [QuotaProductUsage] { products ?? [] }
    var isStale: Bool { stale == true }
    var isPaused: Bool { paused == true }
    var hasCacheError: Bool { cacheError == true }

    var hasDisplayData: Bool {
        !safeWindows.isEmpty
            || remaining != nil
            || spent != nil
            || (credits ?? 0) > 0
            || (creditNote?.isEmpty == false)
    }

    var isSoftStaleError: Bool {
        error != nil && hasDisplayData
    }

    var isHardError: Bool {
        guard let error else { return false }
        if error == "polling_paused" || error == "polling_wait" { return false }
        return !hasDisplayData
    }

    var remainingPercent: Double? {
        guard let remaining, let limit, limit > 0 else { return nil }
        return max(0, min(100, (remaining * 100.0) / limit))
    }

    var displayPlan: String? {
        guard let plan, !plan.isEmpty else { return nil }
        return QuotaFormatter.planName(plan)
    }

    var stableKey: String {
        [kind, title, account ?? "", accountGroup ?? "", workspace ?? ""].joined(separator: "|")
    }
}

// MARK: - View Model Projections

enum QuotaSeverity: Equatable {
    case good
    case warning
    case danger

    static func forPercent(_ value: Double) -> QuotaSeverity {
        if value <= 10 { return .danger }
        if value <= 25 { return .warning }
        return .good
    }
}

struct IdentifiedSource: Identifiable, Equatable {
    let id: String
    let source: QuotaSource
}

struct SubscriptionGroup: Identifiable, Equatable {
    let id: String
    let title: String
    let account: String?
    let members: [IdentifiedSource]

    var isMultiWorkspace: Bool { members.count > 1 }
}

struct GeminiBadge: Identifiable, Equatable {
    let id: String
    let shortLabel: String
    let fullLabel: String
    let remaining: Double
    let reset: Double?
}

struct MenuBarMetric: Identifiable, Equatable {
    let key: String
    let fullName: String
    let percent: Double

    var id: String { key }
    var severity: QuotaSeverity { QuotaSeverity.forPercent(percent) }
}

enum MenuBarStyle: String, CaseIterable {
    case compactGrid = "compact_grid"
    case miniBars = "mini_bars"
    case singleLine = "single_line"

    var displayName: String {
        switch self {
        case .compactGrid: return "双行四指标（C/G/K/A）"
        case .miniBars: return "极简水位柱"
        case .singleLine: return "单行精简"
        }
    }
}

struct GlobalSyncSummary: Equatable {
    let text: String
    let detailTooltip: String?
    let severity: SyncSeverity
    let latestFetchedAt: Date?
    let hasCacheError: Bool

    enum SyncSeverity: Equatable {
        case ok
        case paused
        case warning
        case refreshing
    }
}

struct DashboardSections: Equatable {
    let balanceCards: [IdentifiedSource]
    let openAICosts: [IdentifiedSource]
    let subscriptionGroups: [SubscriptionGroup]
    let geminiAccounts: [IdentifiedSource]

    var isEmpty: Bool {
        balanceCards.isEmpty && openAICosts.isEmpty && subscriptionGroups.isEmpty && geminiAccounts.isEmpty
    }
}

// MARK: - Grouping, Formatting & Domain Rules

enum QuotaFormatter {
    private static let errorMessages: [String: String] = [
        "not_configured": "未配置额度来源",
        "not_logged_in": "未找到登录信息",
        "token_expired": "登录已过期 · 请在原 Agent 重新登录",
        "auth_error": "登录无效 · 请在原 Agent 重新登录",
        "access_denied": "无权读取额度",
        "rate_limited": "查询限频 · 至少 1 小时后重试",
        "network_error": "连接失败 · 等待下次查询",
        "polling_paused": "非查询时段 · 工作日 09:00–22:00 查询",
        "polling_wait": "等待下次查询 · 每 10 分钟一次",
        "cli_error": "客户端额度读取失败 · 请在原 Agent 查看状态",
        "invalid_response": "额度响应异常",
        "no_quota": "服务未返回可读取额度",
        "no_balance_field": "服务未返回余额",
        "account_mismatch": "账号不匹配 · 已停止展示",
        "https_required": "额度接口必须使用 HTTPS",
        "invalid_credentials": "凭据格式异常",
        "redirect_refused": "额度接口重定向 · 已停止查询",
        "no_project": "缺少有效订阅项目 · 请在原 Agent 核对登录",
        "unsupported_endpoint": "当前登录不支持该额度接口",
        "openai_admin_key_required": "待配置组织 Admin Key · 普通 API Key 无查询权限",
        "hidden_input_required": "请在本机终端隐藏输入 Admin Key"
    ]

    private static let planAliases: [String: String] = [
        "prolite": "Pro",
        "pro": "Pro",
        "team": "Business",
        "plus": "Plus"
    ]

    private static let currencyFormatter2: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.usesGroupingSeparator = true
        formatter.groupingSize = 3
        formatter.groupingSeparator = ","
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter
    }()

    private static let currencyFormatter0: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.usesGroupingSeparator = true
        formatter.groupingSize = 3
        formatter.groupingSeparator = ","
        formatter.minimumFractionDigits = 0
        formatter.maximumFractionDigits = 0
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter
    }()

    private static let timeOnlyFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        return f
    }()

    private static let monthDayTimeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "MM-dd HH:mm"
        return f
    }()

    private static let monthDaySlashFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "MM/dd"
        return f
    }()

    static func planName(_ raw: String) -> String {
        planAliases[raw] ?? raw
    }

    static func errorMessage(for code: String, kind: String) -> String {
        if kind == "openai_costs" && (code == "auth_error" || code == "access_denied") {
            return "Admin Key 无效或无权读取组织费用"
        }
        return errorMessages[code] ?? "额度暂不可用"
    }

    static func queryStoppedMessage(for source: QuotaSource) -> String? {
        guard let reason = source.queryStopped, !reason.isEmpty else { return nil }
        switch reason {
        case "balance":
            return "余额不足 · 已停止查询"
        case "exhausted":
            return "本月额度已用尽 · 已停止查询"
        default:
            return "已停止查询"
        }
    }

    static func percent(_ value: Double) -> String {
        if value > 0 && value < 1 { return "<1%" }
        if value > 99 && value < 100 { return "99+%" }
        let rounded = (value * 10.0).rounded() / 10.0
        if rounded == rounded.rounded() {
            return "\(Int(rounded))%"
        }
        return String(format: "%.1f%%", rounded)
    }

    static func integerPercent(_ value: Double) -> String {
        if value > 0 && value < 1 { return "<1%" }
        if value > 99 && value < 100 { return "99%" }
        return "\(Int(max(0, min(100, value)).rounded()))%"
    }

    static func currencySymbol(_ unit: String?) -> String {
        switch unit {
        case "USD", nil, "": return "$"
        case "CNY": return "¥"
        case "EUR": return "€"
        case let other?: return other + " "
        }
    }

    static func amount(_ value: Double, unit: String?) -> String {
        let formatted = currencyFormatter2.string(from: NSNumber(value: value)) ?? String(format: "%.2f", value)
        return currencySymbol(unit) + formatted
    }

    static func compactCap(_ value: Double, unit: String?) -> String {
        let isWhole = abs(value - value.rounded()) < 0.005
        let formatted = isWhole
            ? (currencyFormatter0.string(from: NSNumber(value: value)) ?? String(format: "%.0f", value))
            : (currencyFormatter2.string(from: NSNumber(value: value)) ?? String(format: "%.2f", value))
        return currencySymbol(unit) + formatted
    }

    static func cleanNumber(_ value: Double) -> String {
        if abs(value - value.rounded()) < 0.0001 {
            return "\(Int(value.rounded()))"
        }
        return String(format: "%g", value)
    }

    /// Mirrors cc-token.5m.py quota_label() behavior.
    static func quotaLabel(_ raw: String) -> String {
        let name = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let model: String
        let period: String
        if let range = name.range(of: " · ", options: .backwards) {
            model = String(name[..<range.lowerBound])
            period = String(name[range.upperBound...])
        } else {
            model = ""
            period = name
        }
        let mappings: [(String, String)] = [
            ("five hour limit remaining", "5 小时"),
            ("five hour limit", "5 小时"),
            ("5 hours", "5 小时"),
            ("5 hour", "5 小时"),
            ("weekly limit remaining", "每周"),
            ("weekly limit", "每周"),
            ("weekly", "每周")
        ]
        let foldedPeriod = period.lowercased()
        for (suffix, label) in mappings {
            if foldedPeriod == suffix || foldedPeriod.hasSuffix(" " + suffix) {
                let prefix = String(period.dropLast(suffix.count)).trimmingCharacters(in: .whitespaces)
                if !prefix.isEmpty && !model.isEmpty && prefix.lowercased() != model.lowercased() {
                    return name
                }
                var resolvedModel = model.isEmpty ? prefix : model
                if resolvedModel == "Gemini Models" {
                    resolvedModel = "Gemini"
                } else if resolvedModel == "Claude and GPT models" {
                    resolvedModel = "Claude / GPT"
                }
                return resolvedModel.isEmpty ? label : "\(label) · \(resolvedModel)"
            }
        }
        return name
    }

    static func compactWindowLabel(_ raw: String) -> String {
        let normalized = quotaLabel(raw)
        switch normalized {
        case "5 小时": return "5小时"
        case "月度总额": return "月度"
        default: return normalized
        }
    }

    static func compactResetLabel(_ reset: Double?, now: Date) -> String {
        guard let reset else { return "—" }
        let delta = reset - now.timeIntervalSince1970
        if delta <= 0 { return "待刷新" }
        let minutes = Int(ceil(delta / 60.0))
        if minutes >= 1440 {
            let days = minutes / 1440
            let hours = (minutes % 1440) / 60
            return hours > 0 ? "\(days)天\(hours)时" : "\(days)天"
        }
        if minutes >= 60 {
            let hours = minutes / 60
            let mins = minutes % 60
            return mins > 0 ? "\(hours)时\(mins)分" : "\(hours)小时"
        }
        return "\(minutes)分钟"
    }

    static func detailedResetLabel(_ reset: Double?, now: Date) -> String {
        guard let reset else { return "重置时间未知" }
        let delta = reset - now.timeIntervalSince1970
        if delta <= 0 { return "已到重置时间 · 等待刷新" }
        let minutes = Int(ceil(delta / 60.0))
        let span: String
        if minutes >= 1440 {
            span = "\(minutes / 1440) 天 \((minutes % 1440) / 60) 小时"
        } else if minutes >= 60 {
            span = "\(minutes / 60) 小时 \(minutes % 60) 分"
        } else {
            span = "\(minutes) 分钟"
        }
        let dateStr = monthDayTimeFormatter.string(from: Date(timeIntervalSince1970: reset))
        return "\(span)后重置 · \(dateStr)"
    }

    static func exactResetDate(_ reset: Double?) -> String? {
        guard let reset else { return nil }
        return monthDayTimeFormatter.string(from: Date(timeIntervalSince1970: reset))
    }

    static func shortTimestamp(_ timestamp: Double, relativeTo now: Date) -> String {
        let date = Date(timeIntervalSince1970: timestamp)
        if Calendar.current.isDate(date, inSameDayAs: now) {
            return timeOnlyFormatter.string(from: date)
        }
        return monthDayTimeFormatter.string(from: date)
    }

    static func expirySlashDate(_ timestamp: Double) -> String {
        monthDaySlashFormatter.string(from: Date(timeIntervalSince1970: timestamp))
    }

    static func shortSubscriptionTitle(_ title: String) -> String {
        if title.hasSuffix(" 订阅") {
            return String(title.dropLast(3))
        }
        return title
    }

    /// Mirrors cc-token.5m.py headline calculation for backward compatibility.
    static func menuBarHeadline(sources: [QuotaSource], now: Date) -> String {
        var parts: [String] = []
        for (kind, name) in [("codex", "Codex"), ("kimi", "Kimi")] {
            guard let row = sources.first(where: {
                $0.kind == kind && ($0.error == nil || $0.isStale) && !$0.safeWindows.isEmpty
            }) else { continue }
            let active = row.safeWindows.filter { $0.isHeadline && !$0.isExpired(at: now) }
            if let lowest = active.map(\.remaining).min() {
                parts.append("\(name) \(percent(lowest))")
            }
        }
        return parts.isEmpty ? "AI 额度" : parts.joined(separator: " · ")
    }

    /// Computes compact 4-provider metrics (Codex / Grok / Kimi / Gemini) for the native menu bar.
    /// For multi-workspace/multi-account providers, takes the healthiest active workspace (max of each
    /// workspace's limiting window) so a depleted secondary workspace does not mask available capacity.
    static func menuBarMetrics(sources: [QuotaSource], now: Date) -> [MenuBarMetric] {
        let specs: [(kind: String, key: String, name: String)] = [
            ("codex", "C", "Codex"),
            ("grok", "G", "Grok"),
            ("kimi", "K", "Kimi"),
            ("gemini", "A", "Gemini")
        ]
        var metrics: [MenuBarMetric] = []
        for spec in specs {
            let candidates = sources.filter {
                $0.kind == spec.kind && ($0.error == nil || $0.isStale) && !$0.safeWindows.isEmpty
            }
            var bestAvailable: Double? = nil
            for row in candidates {
                let active = row.safeWindows.filter { $0.isHeadline && !$0.isExpired(at: now) }
                if let limiting = active.map(\.remaining).min() {
                    if let current = bestAvailable {
                        bestAvailable = max(current, limiting)
                    } else {
                        bestAvailable = limiting
                    }
                }
            }
            if let value = bestAvailable {
                metrics.append(MenuBarMetric(key: spec.key, fullName: spec.name, percent: value))
            }
        }
        return metrics
    }

    static func menuBarTooltip(metrics: [MenuBarMetric], isRefreshing: Bool) -> String {
        let summary = metrics.isEmpty
            ? "AI 额度"
            : metrics.map { "\($0.fullName) \(percent($0.percent))" }.joined(separator: " · ")
        return isRefreshing ? "正在刷新 · \(summary)" : summary
    }

    static func sortedSubscriptionWindows(_ windows: [QuotaWindow]) -> [QuotaWindow] {
        windows.sorted { lhs, rhs in
            let lKey = lhs.name.components(separatedBy: " · ").last?.lowercased() ?? ""
            let rKey = rhs.name.components(separatedBy: " · ").last?.lowercased() ?? ""
            let lIsFive = lKey.hasPrefix("5 小时") || lKey.hasPrefix("5 hour") || lKey.hasPrefix("five hour")
            let rIsFive = rKey.hasPrefix("5 小时") || rKey.hasPrefix("5 hour") || rKey.hasPrefix("five hour")
            if lIsFive != rIsFive { return lIsFive }
            return false
        }
    }

    static func geminiBadges(for source: QuotaSource) -> [GeminiBadge] {
        var grouped: [String: [(QuotaWindow, String)]] = [:]
        var modelOrder: [String] = []
        for win in source.safeWindows {
            let label = quotaLabel(win.name)
            let period: String
            let model: String
            if let sep = label.range(of: " · ") {
                let p = String(label[..<sep.lowerBound])
                let m = String(label[sep.upperBound...])
                if p == "5 小时" || p == "每周" {
                    period = p
                    model = m
                } else {
                    period = label
                    model = ""
                }
            } else {
                period = label
                model = ""
            }
            if grouped[model] == nil { modelOrder.append(model) }
            grouped[model, default: []].append((win, period))
        }

        var result: [GeminiBadge] = []
        var idx = 0
        for model in modelOrder {
            let entries = (grouped[model] ?? []).sorted { lhs, rhs in
                let l5 = lhs.1 == "5 小时"
                let r5 = rhs.1 == "5 小时"
                return l5 && !r5
            }
            for (win, period) in entries {
                let short: String
                switch period {
                case "5 小时": short = "5h"
                case "每周": short = "周"
                default: short = period
                }
                result.append(GeminiBadge(
                    id: "\(idx)-\(win.name)",
                    shortLabel: short,
                    fullLabel: quotaLabel(win.name),
                    remaining: win.remaining,
                    reset: win.reset
                ))
                idx += 1
            }
        }
        return result
    }

    static func buildSections(from sources: [QuotaSource]) -> DashboardSections {
        var balances: [IdentifiedSource] = []
        var openAI: [IdentifiedSource] = []
        var gemini: [IdentifiedSource] = []
        var subRaw: [IdentifiedSource] = []

        var keyCounts: [String: Int] = [:]
        func wrap(_ src: QuotaSource) -> IdentifiedSource {
            let base = src.stableKey
            let count = keyCounts[base, default: 0]
            keyCounts[base] = count + 1
            return IdentifiedSource(id: "\(base)#\(count)", source: src)
        }

        for src in sources {
            let wrapped = wrap(src)
            switch src.kind {
            case "balance":
                balances.append(wrapped)
            case "openai_costs":
                openAI.append(wrapped)
            case "gemini":
                gemini.append(wrapped)
            default:
                subRaw.append(wrapped)
            }
        }

        // Group Codex accounts sharing the same account_group hash (matching cc-token.5m.py).
        var groupMap: [String: [IdentifiedSource]] = [:]
        for item in subRaw where item.source.kind == "codex" {
            if let g = item.source.accountGroup, !g.isEmpty {
                groupMap[g, default: []].append(item)
            }
        }

        var groups: [SubscriptionGroup] = []
        var seenGroups: Set<String> = []
        for item in subRaw {
            if item.source.kind == "codex",
               let g = item.source.accountGroup,
               let members = groupMap[g],
               members.count > 1 {
                if seenGroups.insert(g).inserted {
                    groups.append(SubscriptionGroup(
                        id: "group-\(g)",
                        title: shortSubscriptionTitle(members[0].source.title),
                        account: members[0].source.account,
                        members: members
                    ))
                }
            } else {
                groups.append(SubscriptionGroup(
                    id: item.id,
                    title: shortSubscriptionTitle(item.source.title),
                    account: item.source.account,
                    members: [item]
                ))
            }
        }

        return DashboardSections(
            balanceCards: balances,
            openAICosts: openAI,
            subscriptionGroups: groups,
            geminiAccounts: gemini
        )
    }

    static func shortErrorReason(for code: String, kind: String) -> String {
        if kind == "openai_costs" && (code == "auth_error" || code == "access_denied") {
            return "Admin Key 无效"
        }
        switch code {
        case "network_error": return "连接失败"
        case "rate_limited": return "查询限频"
        case "token_expired": return "登录已过期"
        case "auth_error": return "登录无效"
        case "access_denied": return "无权读取"
        case "cli_error": return "CLI 读取失败"
        case "invalid_response": return "响应异常"
        case "no_quota": return "无可用额度"
        case "no_balance_field": return "未返回余额"
        case "polling_paused": return "非查询时段"
        case "polling_wait": return "等待查询"
        case "not_configured": return "未配置"
        case "not_logged_in": return "未登录"
        case "openai_admin_key_required": return "待配 Admin Key"
        default: return "暂不可用"
        }
    }

    static func sourceDisplayName(_ source: QuotaSource) -> String {
        var parts = [shortSubscriptionTitle(source.title)]
        if let ws = source.workspace, !ws.isEmpty, source.kind == "codex" {
            parts.append(ws)
        } else if let acct = source.account, !acct.isEmpty {
            parts.append(acct)
        }
        return parts.joined(separator: " · ")
    }

    static func globalSyncSummary(
        sources: [QuotaSource],
        isRefreshing: Bool,
        loadError: String?,
        now: Date
    ) -> GlobalSyncSummary {
        let latestTS = sources.compactMap(\.fetchedAt).max()
        let latestDate = latestTS.map { Date(timeIntervalSince1970: $0) }
        let hasCacheError = sources.contains(where: \.hasCacheError)

        let issueSources = sources.filter { $0.isSoftStaleError || $0.isHardError }
        let issueTooltip: String? = issueSources.isEmpty ? nil : issueSources.map { src in
            let reason = shortErrorReason(for: src.error ?? "", kind: src.kind)
            if src.isStale, let ts = src.fetchedAt {
                return "\(sourceDisplayName(src))：\(reason)（\(shortTimestamp(ts, relativeTo: now)) 旧数据）"
            }
            return "\(sourceDisplayName(src))：\(reason)"
        }.joined(separator: "\n")

        if isRefreshing {
            let label = latestTS.map { "刷新中 · 上次 \(shortTimestamp($0, relativeTo: now))" } ?? "正在刷新额度…"
            return GlobalSyncSummary(text: label, detailTooltip: issueTooltip, severity: .refreshing, latestFetchedAt: latestDate, hasCacheError: hasCacheError)
        }

        if let loadError, !loadError.isEmpty {
            let suffix = latestTS.map { " · 保留 \(shortTimestamp($0, relativeTo: now)) 数据" } ?? ""
            return GlobalSyncSummary(text: loadError + suffix, detailTooltip: issueTooltip, severity: .warning, latestFetchedAt: latestDate, hasCacheError: hasCacheError)
        }

        let anyPaused = sources.contains(where: \.isPaused)
        if anyPaused {
            if let latestTS {
                return GlobalSyncSummary(
                    text: "非查询时段 · \(shortTimestamp(latestTS, relativeTo: now)) 缓存",
                    detailTooltip: issueTooltip,
                    severity: .paused,
                    latestFetchedAt: latestDate,
                    hasCacheError: hasCacheError
                )
            }
            return GlobalSyncSummary(text: "非查询时段 · 等待工作日查询", detailTooltip: issueTooltip, severity: .paused, latestFetchedAt: nil, hasCacheError: hasCacheError)
        }

        if let latestTS {
            let timeStr = shortTimestamp(latestTS, relativeTo: now)
            let hardCount = sources.filter(\.isHardError).count
            let staleCount = sources.filter(\.isSoftStaleError).count
            if hardCount > 0 && staleCount > 0 {
                return GlobalSyncSummary(
                    text: "\(timeStr) 同步 · \(hardCount + staleCount) 项异常",
                    detailTooltip: issueTooltip,
                    severity: .warning,
                    latestFetchedAt: latestDate,
                    hasCacheError: hasCacheError
                )
            }
            if hardCount > 0 {
                return GlobalSyncSummary(
                    text: "\(timeStr) 同步 · \(hardCount) 项读取失败",
                    detailTooltip: issueTooltip,
                    severity: .warning,
                    latestFetchedAt: latestDate,
                    hasCacheError: hasCacheError
                )
            }
            if staleCount > 0 {
                return GlobalSyncSummary(
                    text: "\(timeStr) 同步 · \(staleCount) 项沿用旧数据",
                    detailTooltip: issueTooltip,
                    severity: .warning,
                    latestFetchedAt: latestDate,
                    hasCacheError: hasCacheError
                )
            }
            return GlobalSyncSummary(text: "\(timeStr) 同步", detailTooltip: nil, severity: .ok, latestFetchedAt: latestDate, hasCacheError: hasCacheError)
        }

        if sources.isEmpty {
            return GlobalSyncSummary(text: "等待加载额度…", detailTooltip: nil, severity: .paused, latestFetchedAt: nil, hasCacheError: hasCacheError)
        }
        return GlobalSyncSummary(text: "等待首次查询", detailTooltip: issueTooltip, severity: .paused, latestFetchedAt: nil, hasCacheError: hasCacheError)
    }

    static func openAIRules(for source: QuotaSource) -> [String] {

        var rules: [String] = []
        if let day = source.grantDay, let monthly = source.monthlyCreditUSD, day > 0, monthly > 0 {
            rules.append("每月 \(cleanNumber(day)) 日发放 $\(cleanNumber(monthly))")
        }
        if let expires = source.expires {
            rules.append("\(expirySlashDate(expires)) 到期")
        }
        if let threshold = source.stopAtRemainingUSD, threshold >= 0 {
            rules.append("剩余 ≤ $\(cleanNumber(threshold)) 停查")
        }
        if source.queryStopped != nil {
            rules.append("新额度到账后自动恢复")
        }
        return rules
    }
}

// MARK: - Local token usage statistics

struct UsagePayload: Codable, Equatable {
    let version: String
    let generatedAt: Double
    let windowDays: Int?
    let sources: [UsageSource]
    let errors: [String]?
    let notes: [String]?

    enum CodingKeys: String, CodingKey {
        case version, sources, errors, notes
        case generatedAt = "generated_at"
        case windowDays = "window_days"
    }
}

struct UsageSource: Codable, Equatable, Identifiable {
    let id: String
    let kind: String
    let name: String
    let home: String
    let lastActivity: Double?
    let days: [String: UsageCounters]
    let hours: [Int]?

    enum CodingKeys: String, CodingKey {
        case id, kind, name, home, days, hours
        case lastActivity = "last_activity"
    }

    func counters(fromDay start: Int, toDay end: Int) -> UsageCounters {
        var total = UsageCounters()
        for (day, counters) in days {
            guard let number = UsageDay.number(day), number >= start, number <= end else { continue }
            total = total + counters
        }
        return total
    }

    func counters(from start: Date, to end: Date = Date(), calendar: Calendar = .current) -> UsageCounters {
        counters(fromDay: UsageDay.number(start, calendar: calendar) ?? 0,
                 toDay: UsageDay.number(end, calendar: calendar) ?? Int.max)
    }
}

struct UsageCounters: Codable, Equatable {
    var input: Int
    var cached: Int
    var output: Int
    var reasoning: Int
    var total: Int
    var requests: Int

    init(input: Int = 0, cached: Int = 0, output: Int = 0, reasoning: Int = 0, total: Int = 0, requests: Int = 0) {
        self.input = input
        self.cached = cached
        self.output = output
        self.reasoning = reasoning
        self.total = total
        self.requests = requests
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        input = (try? container.decode(Int.self, forKey: .input)) ?? 0
        cached = (try? container.decode(Int.self, forKey: .cached)) ?? 0
        output = (try? container.decode(Int.self, forKey: .output)) ?? 0
        reasoning = (try? container.decode(Int.self, forKey: .reasoning)) ?? 0
        total = (try? container.decode(Int.self, forKey: .total)) ?? (input + output)
        requests = (try? container.decode(Int.self, forKey: .requests)) ?? 0
    }

    static func + (lhs: UsageCounters, rhs: UsageCounters) -> UsageCounters {
        UsageCounters(input: lhs.input + rhs.input,
                      cached: lhs.cached + rhs.cached,
                      output: lhs.output + rhs.output,
                      reasoning: lhs.reasoning + rhs.reasoning,
                      total: lhs.total + rhs.total,
                      requests: lhs.requests + rhs.requests)
    }
}

enum UsageDay {
    static func number(_ value: String) -> Int? {
        let parts = value.split(separator: "-")
        guard parts.count == 3,
              let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2]) else {
            return nil
        }
        return year * 10000 + month * 100 + day
    }

    static func number(_ date: Date, calendar: Calendar = .current) -> Int? {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        guard let year = parts.year, let month = parts.month, let day = parts.day else { return nil }
        return year * 10000 + month * 100 + day
    }

    static func label(_ value: Int) -> String {
        String(format: "%02d-%02d", (value / 100) % 100, value % 100)
    }

    static func monthLabel(_ value: Int) -> String {
        String(format: "%04d-%02d", value / 100, value % 100)
    }
}

enum UsageFormatter {
    static func compactTokens(_ value: Int) -> String {
        let number = Double(max(0, value))
        if number >= 1_000_000_000 { return String(format: "%.1fB", number / 1_000_000_000) }
        if number >= 1_000_000 { return String(format: "%.1fM", number / 1_000_000) }
        if number >= 1_000 { return String(format: "%.1fK", number / 1_000) }
        return String(value)
    }

    static func compactCount(_ value: Int) -> String {
        let number = Double(max(0, value))
        if number >= 1_000_000 { return String(format: "%.1fM", number / 1_000_000) }
        if number >= 1_000 { return String(format: "%.1fK", number / 1_000) }
        return String(value)
    }
}
