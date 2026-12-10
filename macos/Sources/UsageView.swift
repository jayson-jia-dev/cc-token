import SwiftUI

enum UsageRange: String, CaseIterable, Identifiable {
    case today
    case week
    case month
    case all

    var id: String { rawValue }

    var title: String {
        switch self {
        case .today: return "今天"
        case .week: return "7 天"
        case .month: return "30 天"
        case .all: return "所有"
        }
    }

    var days: Int {
        switch self {
        case .today: return 1
        case .week: return 7
        case .month: return 30
        case .all: return 30
        }
    }

    var isAllTime: Bool { self == .all }
}

struct UsageView: View {
    let payload: UsagePayload
    let theme: QuotaTheme
    let now: Date
    let isRefreshing: Bool
    let onRefresh: () -> Void

    @State private var range: UsageRange = .week

    private var calendar: Calendar { .current }

    private var startDay: Int {
        if range.isAllTime {
            return payload.sources
                .flatMap { $0.days.keys }
                .compactMap { UsageDay.number($0) }
                .min() ?? 0
        }
        let midnight = calendar.startOfDay(for: now)
        let start = calendar.date(byAdding: .day, value: -(range.days - 1), to: midnight) ?? midnight
        return UsageDay.number(start, calendar: calendar) ?? 0
    }

    private var endDay: Int {
        UsageDay.number(now, calendar: calendar) ?? Int.max
    }

    private var rows: [UsageRow] {
        payload.sources.compactMap { source in
            guard !source.days.isEmpty else { return nil }
            let counters = source.counters(fromDay: startDay, toDay: endDay)
            return UsageRow(source: source, counters: counters)
        }
        .sorted { lhs, rhs in
            if lhs.source.kind != rhs.source.kind {
                return kindOrder(lhs.source.kind) < kindOrder(rhs.source.kind)
            }
            return lhs.counters.total > rhs.counters.total
        }
    }

    private var totals: UsageCounters {
        rows.reduce(UsageCounters()) { $0 + $1.counters }
    }

    private var chartPoints: [(key: Int, total: Int)] {
        if range == .today {
            var hourly = [Int](repeating: 0, count: 24)
            for source in payload.sources {
                for (index, value) in (source.hours ?? []).enumerated() where index < 24 {
                    hourly[index] += value
                }
            }
            return (0..<24).map { (key: $0, total: hourly[$0]) }
        }
        var buckets: [Int: Int] = [:]
        for source in payload.sources {
            for (day, counters) in source.days {
                guard let number = UsageDay.number(day), number >= startDay, number <= endDay else { continue }
                buckets[number, default: 0] += counters.total
            }
        }
        if range.isAllTime {
            var months: [Int: Int] = [:]
            for (day, total) in buckets {
                months[day / 100, default: 0] += total
            }
            return months.sorted { $0.key < $1.key }.map { (key: $0.key, total: $0.value) }
        }
        let midnight = calendar.startOfDay(for: now)
        let start = calendar.date(byAdding: .day, value: -(range.days - 1), to: midnight) ?? midnight
        return (0..<range.days).compactMap { offset in
            guard let date = calendar.date(byAdding: .day, value: offset, to: start),
                  let key = UsageDay.number(date, calendar: calendar) else { return nil }
            return (key, buckets[key] ?? 0)
        }
    }

    private func chartLabel(_ key: Int) -> String {
        if range == .today { return String(format: "%02d:00", key) }
        return range.isAllTime ? UsageDay.monthLabel(key) : UsageDay.label(key)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Picker("", selection: $range) {
                    ForEach(UsageRange.allCases) { item in
                        Text(item.title).tag(item)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()

                Spacer(minLength: 4)

                Button(action: onRefresh) {
                    Image(systemName: "arrow.triangle.2.circlepath")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(theme.secondaryText)
                        .frame(width: 24, height: 22)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(theme.cardBackground)
                        )
                }
                .buttonStyle(.plain)
                .disabled(isRefreshing)
                .help(isRefreshing ? "正在扫描用量…" : "重新扫描本地会话")
            }

            summaryCard
            chartCard
            sourceList

            if let notes = payload.notes, !notes.isEmpty {
                Text(notes.joined(separator: " · "))
                    .font(.system(size: 9.5))
                    .foregroundStyle(theme.secondaryText)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let errors = payload.errors, !errors.isEmpty {
                Text(errors.prefix(2).joined(separator: " · "))
                    .font(.system(size: 10))
                    .foregroundStyle(theme.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Text("扫描本地会话日志 · 全历史 · 最近同步 \(timeLabel)")
                .font(.system(size: 9.5))
                .foregroundStyle(theme.tertiaryText)
        }
    }

    private var summaryCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(UsageFormatter.compactTokens(totals.total))
                    .font(.system(size: 22, weight: .semibold))
                    .monospacedDigit()
                Text("tokens")
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.tertiaryText)
                Spacer()
                Text("\(UsageFormatter.compactCount(totals.requests)) 次请求")
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.secondaryText)
                    .monospacedDigit()
            }

            HStack(spacing: 12) {
                metric("输入", UsageFormatter.compactTokens(totals.input))
                metric("缓存", UsageFormatter.compactTokens(totals.cached))
                metric("输出", UsageFormatter.compactTokens(totals.output))
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .fill(theme.cardBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(theme.cardBorder, lineWidth: 0.5)
        )
    }

    private func metric(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .font(.system(size: 9.5))
                .foregroundStyle(theme.tertiaryText)
            Text(value)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.secondaryText)
                .monospacedDigit()
        }
    }

    private var chartCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(range == .today ? "今日分时 Tokens" : "每日 Tokens")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(theme.secondaryText)
                Spacer()
                if let first = chartPoints.first?.key, let last = chartPoints.last?.key {
                    Text("\(chartLabel(first)) – \(chartLabel(last))")
                        .font(.system(size: 9.5))
                        .foregroundStyle(theme.tertiaryText)
                        .monospacedDigit()
                }
            }

            let peak = max(1, chartPoints.map(\.total).max() ?? 0)
            HStack(alignment: .bottom, spacing: range == .today ? 3 : (range == .week ? 3 : 1)) {
                ForEach(Array(chartPoints.enumerated()), id: \.offset) { _, item in
                    let height = max(item.total > 0 ? 3 : 1, CGFloat(item.total) / CGFloat(peak) * 42)
                    RoundedRectangle(cornerRadius: 2, style: .continuous)
                        .fill(item.total > 0 ? theme.accent.opacity(0.85) : theme.trackBackground)
                        .frame(maxWidth: .infinity)
                        .frame(height: height)
                        .help("\(chartLabel(item.key)) · \(UsageFormatter.compactTokens(item.total)) tokens")
                }
            }
            .frame(height: 44, alignment: .bottom)
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .fill(theme.cardBackground)
        )
    }

    private var sourceList: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(groupedKinds, id: \.self) { kind in
                let group = rows.filter { $0.source.kind == kind }
                if !group.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(kindTitle(kind))
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(theme.tertiaryText)
                            .textCase(.uppercase)

                        VStack(spacing: 0) {
                            ForEach(Array(group.enumerated()), id: \.element.source.id) { index, row in
                                if index > 0 {
                                    Rectangle()
                                        .fill(theme.innerDivider)
                                        .frame(height: 0.5)
                                        .padding(.horizontal, 11)
                                }
                                sourceRow(row)
                            }
                        }
                        .background(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .fill(theme.cardBackground)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .strokeBorder(theme.cardBorder, lineWidth: 0.5)
                        )
                    }
                }
            }
        }
    }

    private func sourceRow(_ row: UsageRow) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                ProviderDot(color: theme.providerColor(kind: row.source.kind, title: row.source.name))
                Text(row.source.name)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(.primary)
                    .lineLimit(1)
                Spacer(minLength: 6)
                Text(UsageFormatter.compactTokens(row.counters.total))
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.primary)
                    .monospacedDigit()
                Text("tokens")
                    .font(.system(size: 9.5))
                    .foregroundStyle(theme.tertiaryText)
            }

            HStack(spacing: 10) {
                Text("\(UsageFormatter.compactCount(row.counters.requests)) 次请求")
                Text("入 \(UsageFormatter.compactTokens(row.counters.input))")
                Text("出 \(UsageFormatter.compactTokens(row.counters.output))")
                Spacer()
                if let last = row.source.lastActivity {
                    Text("最近 \(lastLabel(last))")
                }
            }
            .font(.system(size: 9.5))
            .foregroundStyle(theme.tertiaryText)
            .monospacedDigit()
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 8)
    }

    private var groupedKinds: [String] {
        var seen: [String] = []
        for row in rows where !seen.contains(row.source.kind) {
            seen.append(row.source.kind)
        }
        return seen
    }

    private var timeLabel: String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: Date(timeIntervalSince1970: payload.generatedAt))
    }

    private func lastLabel(_ timestamp: Double) -> String {
        let date = Date(timeIntervalSince1970: timestamp)
        guard let number = UsageDay.number(date, calendar: calendar) else { return "--" }
        return UsageDay.label(number)
    }

    private func kindOrder(_ kind: String) -> Int {
        switch kind {
        case "codex": return 0
        case "claude": return 1
        case "agy": return 2
        default: return 3
        }
    }

    private func kindTitle(_ kind: String) -> String {
        switch kind {
        case "codex": return "Codex"
        case "claude": return "Claude Code"
        case "agy": return "Antigravity"
        default: return kind
        }
    }
}

private struct UsageRow {
    let source: UsageSource
    let counters: UsageCounters
}
