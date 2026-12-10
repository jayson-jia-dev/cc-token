import SwiftUI

struct ContentHeightPreferenceKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        let next = nextValue()
        if next > 0 { value = next }
    }
}

/// Caps the scrollable area to the remaining panel height while still letting the
/// panel shrink to fit shorter content. A plain `.fixedSize` + `.frame(maxHeight:)`
/// combination keeps the ScrollView at its ideal height, so overflowing content
/// draws over the header/footer instead of scrolling.
private struct CappedScrollLayout: Layout {
    let maxHeight: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard let subview = subviews.first else { return .zero }
        let width = proposal.width ?? 0
        let ideal = subview.sizeThatFits(ProposedViewSize(width: width, height: nil))
        return CGSize(width: width, height: min(ideal.height, maxHeight))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard let subview = subviews.first else { return }
        subview.place(
            at: bounds.origin,
            proposal: ProposedViewSize(width: bounds.width, height: bounds.height)
        )
    }
}

enum PopoverTab: Hashable {
    case quota
    case usage
}

struct QuotaPopoverView: View {
    @ObservedObject var store: QuotaStore
    let onOpenConfig: () -> Void
    let onQuit: () -> Void
    var onHeightChange: ((CGFloat) -> Void)? = nil

    @Environment(\.colorScheme) private var colorScheme
    @State private var expandedIDs: Set<String>
    @State private var hoveredID: String? = nil
    @State private var tab: PopoverTab = .quota

    static let panelWidth: CGFloat = 392
    static let maxPanelHeight: CGFloat = 840

    init(
        store: QuotaStore,
        initialExpandedIDs: Set<String> = [],
        initialTab: PopoverTab = .quota,
        onOpenConfig: @escaping () -> Void,
        onQuit: @escaping () -> Void,
        onHeightChange: ((CGFloat) -> Void)? = nil
    ) {
        self.store = store
        self._expandedIDs = State(initialValue: initialExpandedIDs)
        self._tab = State(initialValue: initialTab)
        self.onOpenConfig = onOpenConfig
        self.onQuit = onQuit
        self.onHeightChange = onHeightChange
    }

    private var theme: QuotaTheme { QuotaTheme(colorScheme: colorScheme) }
    private var sections: DashboardSections { store.sections }
    private var sync: GlobalSyncSummary { store.syncSummary }

    var body: some View {
        VStack(spacing: 0) {
            headerBar
                .padding(.horizontal, 14)
                .padding(.top, 12)
                .padding(.bottom, 9)

            if sync.hasCacheError {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 10))
                    Text("缓存保存失败 · 当前展示实时读取结果")
                        .font(.system(size: 10.5))
                }
                .foregroundStyle(theme.warning)
                .padding(.horizontal, 14)
                .padding(.bottom, 6)
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            tabBar

            Divider()
                .opacity(theme.isDark ? 0.25 : 0.45)

            if tab == .quota {
                mainContent
            } else {
                usageContent
            }

            Divider()
                .opacity(theme.isDark ? 0.25 : 0.45)

            footerBar
                .padding(.horizontal, 14)
                .padding(.vertical, 9)
        }
        .frame(width: Self.panelWidth)
        .background(
            GeometryReader { geo in
                Color.clear.preference(key: ContentHeightPreferenceKey.self, value: geo.size.height)
            }
        )
        .onPreferenceChange(ContentHeightPreferenceKey.self) { height in
            onHeightChange?(min(height, Self.maxPanelHeight))
        }
    }

    // MARK: - Header

    private var headerBar: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("AI 额度")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(.primary)

                HStack(spacing: 5) {
                    if sync.severity == .refreshing {
                        ProgressView()
                            .controlSize(.mini)
                            .scaleEffect(0.75)
                            .frame(width: 10, height: 10)
                    } else {
                        Circle()
                            .fill(syncDotColor)
                            .frame(width: 6, height: 6)
                    }
                    Text(sync.text)
                        .font(.system(size: 11))
                        .foregroundStyle(syncTextColor)
                        .monospacedDigit()
                        .lineLimit(1)
                }
                .help(sync.detailTooltip ?? "")
            }

            Spacer(minLength: 8)

            RefreshIconButton(
                isRefreshing: store.isRefreshing,
                theme: theme,
                action: { store.manualRefresh() }
            )
        }
    }

    private var syncDotColor: Color {
        switch sync.severity {
        case .ok: return theme.good
        case .paused: return theme.tertiaryText
        case .warning: return theme.warning
        case .refreshing: return theme.accent
        }
    }

    private var syncTextColor: Color {
        switch sync.severity {
        case .warning: return theme.warning
        case .refreshing: return theme.accent
        default: return theme.secondaryText
        }
    }

    private var tabBar: some View {
        Picker("", selection: $tab) {
            Text("额度").tag(PopoverTab.quota)
            Text("统计").tag(PopoverTab.usage)
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .padding(.horizontal, 14)
        .padding(.bottom, 8)
        .onChange(of: tab) { value in
            if value == .usage {
                store.loadUsage()
            }
        }
    }

    @ViewBuilder
    private var usageContent: some View {
        if let usage = store.usage {
            CappedScrollLayout(maxHeight: Self.maxPanelHeight - 140) {
                ScrollView(.vertical, showsIndicators: false) {
                    UsageView(
                        payload: usage,
                        theme: theme,
                        now: store.now,
                        isRefreshing: store.isLoadingUsage,
                        onRefresh: { store.loadUsage(force: true) }
                    )
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                }
                .clipped()
            }
        } else if store.isLoadingUsage {
            VStack(spacing: 8) {
                ProgressView()
                    .controlSize(.small)
                Text("首次扫描本地会话，约需 30–60 秒…")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.secondaryText)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 26)
        } else {
            VStack(spacing: 8) {
                Image(systemName: "chart.bar.xaxis")
                    .font(.system(size: 20))
                    .foregroundStyle(theme.tertiaryText)
                Text(store.usageError ?? "尚未扫描用量")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(theme.secondaryText)
                Button("开始扫描") { store.loadUsage(force: true) }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 24)
        }
    }

    // MARK: - Main Content

    @ViewBuilder
    private var mainContent: some View {
        if sections.isEmpty {
            emptyState
                .padding(.horizontal, 14)
                .padding(.vertical, 28)
        } else {
            let stack = VStack(alignment: .leading, spacing: 9) {
                if !sections.balanceCards.isEmpty || !sections.openAICosts.isEmpty {
                    balancesSection
                }
                if !sections.subscriptionGroups.isEmpty {
                    subscriptionsSection
                }
                if !sections.geminiAccounts.isEmpty {
                    geminiSection
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)

            // Allow scrolling cleanly if user has many accounts or expanded drawers.
            // Reserve enough room for the header, footer and dividers so the panel
            // never exceeds maxPanelHeight once content starts scrolling.
            CappedScrollLayout(maxHeight: Self.maxPanelHeight - 100) {
                ScrollView(.vertical, showsIndicators: false) {
                    stack
                }
                .clipped()
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 8) {
            Image(systemName: store.isRefreshing ? "arrow.triangle.2.circlepath" : "gauge.with.dots.needle.33percent")
                .font(.system(size: 22))
                .foregroundStyle(theme.tertiaryText)
            Text(store.loadError ?? (store.isRefreshing ? "正在读取额度…" : "暂无额度数据"))
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.secondaryText)
            if !store.isRefreshing {
                Button("立即刷新") { store.manualRefresh() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
            }
        }
        .frame(maxWidth: .infinity)
    }

    // MARK: - Section 1: API Balances

    private var balancesSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionTitle(title: "API 余额", theme: theme)

            if !sections.balanceCards.isEmpty {
                let rows = stride(from: 0, to: sections.balanceCards.count, by: 2).map { index in
                    Array(sections.balanceCards[index..<min(index + 2, sections.balanceCards.count)])
                }
                VStack(spacing: 8) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, pair in
                        HStack(alignment: .top, spacing: 8) {
                            ForEach(pair) { item in
                                balanceCardView(item)
                            }
                        }
                        .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            ForEach(sections.openAICosts) { item in
                openAICostCardView(item)
            }
        }
    }

    private func balanceCardView(_ item: IdentifiedSource) -> some View {
        let source = item.source
        let dotColor = theme.providerColor(kind: source.kind, title: source.title)
        let pct = source.remainingPercent
        let barColor = pct.map { theme.statusColor(forPercent: $0) } ?? dotColor

        return QuotaCard(theme: theme, paddingHorizontal: 11, paddingVertical: 10) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 5) {
                    ProviderDot(color: dotColor)
                    Text(source.title)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if source.isSoftStaleError {
                        staleChip(for: source)
                    } else if isOutOfSync(source) {
                        outOfSyncTag(source.fetchedAt)
                    }
                    if let pct {
                        Text(QuotaFormatter.percent(pct))
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(barColor)
                            .monospacedDigit()
                    } else if source.remaining != nil {
                        Text("可用")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(theme.tertiaryText)
                    }
                }

                if let remaining = source.remaining {
                    HStack(alignment: .firstTextBaseline, spacing: 3) {
                        Text(QuotaFormatter.amount(remaining, unit: source.unit))
                            .font(.system(size: 17, weight: .semibold, design: .rounded))
                            .foregroundStyle(.primary)
                            .monospacedDigit()
                            .lineLimit(1)
                            .minimumScaleFactor(0.82)
                        if let limit = source.limit, limit > 0 {
                            Text("/ \(QuotaFormatter.compactCap(limit, unit: source.unit))")
                                .font(.system(size: 11))
                                .foregroundStyle(theme.secondaryText)
                                .monospacedDigit()
                                .lineLimit(1)
                        }
                    }

                    if let pct {
                        SmoothProgressBar(
                            percent: pct,
                            color: barColor,
                            trackColor: theme.trackBackground,
                            height: 4.5
                        )
                        .padding(.top, 1)
                    } else {
                        Text("官方真实余额")
                            .font(.system(size: 10))
                            .foregroundStyle(theme.tertiaryText)
                    }
                }

                if let err = source.error, !source.hasDisplayData {
                    hardErrorBanner(
                        QuotaFormatter.errorMessage(for: err, kind: source.kind),
                        isNeutral: err == "polling_paused" || err == "polling_wait"
                    )
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }

    private func openAICostCardView(_ item: IdentifiedSource) -> some View {
        let source = item.source
        let isExpanded = expandedIDs.contains(item.id)
        let isHovered = hoveredID == item.id
        let pct = source.remainingPercent
        let barColor = pct.map { theme.statusColor(forPercent: $0) } ?? theme.good
        let dotColor = theme.providerColor(kind: source.kind, title: source.title)
        let rules = QuotaFormatter.openAIRules(for: source)
        let hasDetails = !rules.isEmpty || (source.creditNote?.isEmpty == false) || source.period != nil || source.queryStopped != nil || source.isSoftStaleError

        return Button {
            guard hasDetails else { return }
            withAnimation(.spring(response: 0.26, dampingFraction: 0.86)) {
                toggleExpanded(item.id)
            }
        } label: {
            QuotaCard(theme: theme, paddingHorizontal: 11, paddingVertical: 10, isHighlighted: hasDetails && isHovered) {
                VStack(alignment: .leading, spacing: 6) {
                    // Header row
                    HStack(spacing: 6) {
                        ProviderDot(color: dotColor)
                        Text(source.title)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.primary)
                            .lineLimit(1)

                        if source.queryStopped != nil {
                            StatusPill(text: "已停查", color: theme.warning)
                        } else if source.isSoftStaleError {
                            staleChip(for: source)
                        } else if isOutOfSync(source) {
                            outOfSyncTag(source.fetchedAt)
                        }

                        Spacer(minLength: 6)

                        if let spent = source.spent, source.remaining != nil {
                            Text("已花 \(QuotaFormatter.amount(spent, unit: source.unit))")
                                .font(.system(size: 11))
                                .foregroundStyle(theme.secondaryText)
                                .monospacedDigit()
                        }

                        if hasDetails {
                            Image(systemName: "chevron.down")
                                .font(.system(size: 9.5, weight: .semibold))
                                .foregroundStyle(theme.tertiaryText)
                                .rotationEffect(.degrees(isExpanded ? 180 : 0))
                        }
                    }

                    // Primary metric row
                    if let remaining = source.remaining {
                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                            Text(QuotaFormatter.amount(remaining, unit: source.unit))
                                .font(.system(size: 17, weight: .semibold, design: .rounded))
                                .foregroundStyle(.primary)
                                .monospacedDigit()
                            if let limit = source.limit, limit > 0 {
                                Text("/ \(QuotaFormatter.compactCap(limit, unit: source.unit))")
                                    .font(.system(size: 11))
                                    .foregroundStyle(theme.secondaryText)
                                    .monospacedDigit()
                            }
                            Spacer(minLength: 6)
                            if let expires = source.expires {
                                Text("\(QuotaFormatter.expirySlashDate(expires)) 到期")
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(theme.tertiaryText)
                                    .monospacedDigit()
                                if pct != nil {
                                    Text("·")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(theme.tertiaryText.opacity(0.6))
                                }
                            }
                            if let pct {
                                Text(QuotaFormatter.percent(pct))
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .foregroundStyle(barColor)
                                    .monospacedDigit()
                            }
                        }

                        if let pct {
                            SmoothProgressBar(
                                percent: pct,
                                color: barColor,
                                trackColor: theme.trackBackground,
                                height: 4.5
                            )
                        }
                    } else if let spent = source.spent {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(QuotaFormatter.amount(spent, unit: source.unit))
                                .font(.system(size: 17, weight: .semibold, design: .rounded))
                                .foregroundStyle(.primary)
                                .monospacedDigit()
                            Text(source.queryStopped != nil ? "上次账单" : "累计已花费")
                                .font(.system(size: 11))
                                .foregroundStyle(theme.secondaryText)
                        }
                    }

                    if let err = source.error, !source.hasDisplayData {
                        hardErrorBanner(
                            QuotaFormatter.errorMessage(for: err, kind: source.kind),
                            isNeutral: err == "polling_paused" || err == "polling_wait"
                        )
                    }

                    // Expandable secondary details drawer
                    if isExpanded && hasDetails {
                        VStack(alignment: .leading, spacing: 4) {
                            if let err = source.error, source.isSoftStaleError {
                                inlineNotice(
                                    QuotaFormatter.errorMessage(for: err, kind: source.kind),
                                    staleTimestamp: source.isStale ? source.fetchedAt : nil,
                                    isWarning: true
                                )
                            }
                            if let stoppedMsg = QuotaFormatter.queryStoppedMessage(for: source) {
                                HStack(spacing: 4) {
                                    Image(systemName: "pause.circle.fill")
                                        .font(.system(size: 9.5))
                                    Text(stoppedMsg)
                                        .font(.system(size: 10.5, weight: .medium))
                                }
                                .foregroundStyle(theme.warning)
                            }
                            if !rules.isEmpty {
                                Text(rules.joined(separator: " · "))
                                    .font(.system(size: 10.5))
                                    .foregroundStyle(theme.secondaryText)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let note = source.creditNote, !note.isEmpty {
                                HStack(spacing: 4) {
                                    Text(note)
                                    if let period = source.period, !period.isEmpty {
                                        Text("· 自 \(period)")
                                            .monospacedDigit()
                                    }
                                }
                                .font(.system(size: 10))
                                .foregroundStyle(theme.tertiaryText)
                                .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .padding(.horizontal, 9)
                        .padding(.vertical, 7)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(theme.drawerBackground)
                        )
                        .padding(.top, 2)
                        .transition(.opacity.combined(with: .move(edge: .top)))
                    }
                }
            }
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            hoveredID = hovering ? item.id : (hoveredID == item.id ? nil : hoveredID)
        }
        .help(hasDetails ? (isExpanded ? "点击收起规则说明" : "点击展开额度规则与账单说明") : "")
    }

    // MARK: - Section 2: Subscriptions

    private var subscriptionsSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionTitle(title: "订阅周期", theme: theme)

            QuotaCard(theme: theme, paddingHorizontal: 0, paddingVertical: 3) {
                VStack(spacing: 0) {
                    ForEach(Array(sections.subscriptionGroups.enumerated()), id: \.element.id) { index, group in
                        if index > 0 {
                            Rectangle()
                                .fill(theme.innerDivider)
                                .frame(height: 0.5)
                                .padding(.horizontal, 12)
                        }
                        subscriptionGroupView(group)
                    }
                }
            }
        }
    }

    private func subscriptionGroupView(_ group: SubscriptionGroup) -> some View {
        let isExpanded = expandedIDs.contains(group.id)
        let isHovered = hoveredID == group.id
        let primarySource = group.members[0].source
        let dotColor = theme.providerColor(kind: primarySource.kind, title: primarySource.title)

        return Button {
            withAnimation(.spring(response: 0.26, dampingFraction: 0.86)) {
                toggleExpanded(group.id)
            }
        } label: {
            VStack(alignment: .leading, spacing: 7) {
                if group.isMultiWorkspace {
                    // Multi-workspace header (e.g. Codex · 15•••@gmail.com)
                    HStack(spacing: 6) {
                        ProviderDot(color: dotColor)
                        Text(group.title)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.primary)
                        if let account = group.account, !account.isEmpty {
                            Text(account)
                                .font(.system(size: 11))
                                .foregroundStyle(theme.secondaryText)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(isHovered || isExpanded ? theme.secondaryText : theme.tertiaryText.opacity(0.6))
                            .rotationEffect(.degrees(isExpanded ? 180 : 0))
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(group.members) { member in
                            workspaceBlock(member.source, showExactTimes: isExpanded)
                        }
                    }
                } else {
                    // Single subscription row (e.g. Codex-2, Kimi Code)
                    HStack(spacing: 6) {
                        ProviderDot(color: dotColor)
                        Text(group.title)
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.primary)
                        if let account = group.account, !account.isEmpty {
                            Text(account)
                                .font(.system(size: 11))
                                .foregroundStyle(theme.secondaryText)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 6)
                        if primarySource.isSoftStaleError {
                            staleChip(for: primarySource)
                        } else if isOutOfSync(primarySource) {
                            outOfSyncTag(primarySource.fetchedAt)
                        }
                        if let plan = primarySource.displayPlan {
                            PlanBadge(text: plan, theme: theme)
                                .padding(.trailing, 2)
                        }
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(isHovered || isExpanded ? theme.secondaryText : theme.tertiaryText.opacity(0.6))
                            .rotationEffect(.degrees(isExpanded ? 180 : 0))
                    }

                    subscriptionBody(primarySource, showExactTimes: isExpanded)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7.5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(isHovered ? theme.drawerBackground : Color.clear)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            hoveredID = hovering ? group.id : (hoveredID == group.id ? nil : hoveredID)
        }
        .help(isExpanded ? "点击收起详情" : "点击展开精确重置时间与同步详情")
    }

    private func workspaceBlock(_ source: QuotaSource, showExactTimes: Bool) -> some View {
        let railColor = workspaceAccentColor(source)
        return HStack(alignment: .top, spacing: 8) {
            Capsule(style: .continuous)
                .fill(railColor.opacity(0.75))
                .frame(width: 2.5)
                .padding(.vertical, 2)

            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text(source.workspace ?? "工作空间")
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    if source.isSoftStaleError {
                        staleChip(for: source)
                    } else if isOutOfSync(source) {
                        outOfSyncTag(source.fetchedAt)
                    }
                    if let plan = source.displayPlan {
                        PlanBadge(text: plan, theme: theme)
                    }
                }
                subscriptionBody(source, showExactTimes: showExactTimes)
            }
        }
    }

    private func workspaceAccentColor(_ source: QuotaSource) -> Color {
        if source.error != nil && source.safeWindows.isEmpty {
            return theme.warning
        }
        let active = source.safeWindows.filter { !$0.isExpired(at: store.now) }
        if let lowest = active.map(\.remaining).min() {
            return theme.statusColor(forPercent: lowest)
        }
        return theme.tertiaryText
    }

    @ViewBuilder
    private func subscriptionBody(_ source: QuotaSource, showExactTimes: Bool) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            if let err = source.error, !source.hasDisplayData {
                hardErrorBanner(
                    QuotaFormatter.errorMessage(for: err, kind: source.kind),
                    isNeutral: err == "polling_paused" || err == "polling_wait"
                )
            } else if showExactTimes, let err = source.error, source.isSoftStaleError {
                inlineNotice(
                    QuotaFormatter.errorMessage(for: err, kind: source.kind),
                    staleTimestamp: source.isStale ? source.fetchedAt : nil,
                    isWarning: true
                )
            }

            let windows = QuotaFormatter.sortedSubscriptionWindows(source.safeWindows)
            ForEach(Array(windows.enumerated()), id: \.offset) { _, win in
                quotaWindowRow(win, showExactTimes: showExactTimes)
            }

            if let credits = source.credits, credits > 0 {
                Text("额外积分 \(QuotaFormatter.cleanNumber(credits))")
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.secondaryText)
                    .monospacedDigit()
            }
            if !source.safeProducts.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(source.safeProducts.enumerated()), id: \.offset) { _, prod in
                        productUsageRow(prod)
                    }
                }
                .padding(.top, 1)
            }
            if let note = source.creditNote, !note.isEmpty {
                Text(note)
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.secondaryText)
            }
            if source.error == nil && windows.isEmpty && source.credits == 0 {
                Text("额外积分 0 · 服务未返回周期额度")
                    .font(.system(size: 10.5))
                    .foregroundStyle(theme.secondaryText)
            }
        }
    }

    private func productUsageRow(_ prod: QuotaProductUsage) -> some View {
        let barColor = theme.statusColor(forPercent: max(0, 100 - prod.usedPercent))
        return HStack(spacing: 8) {
            Text(prod.name)
                .font(.system(size: 10))
                .foregroundStyle(theme.tertiaryText)
                .frame(width: 44, alignment: .leading)
                .lineLimit(1)
                .minimumScaleFactor(0.85)

            SmoothProgressBar(
                percent: prod.usedPercent,
                color: barColor.opacity(0.85),
                trackColor: theme.trackBackground,
                height: 3.5
            )

            Text("\(QuotaFormatter.percent(prod.usedPercent)) 已用")
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(theme.secondaryText)
                .monospacedDigit()
                .frame(width: 96, alignment: .trailing)
        }
        .help("\(prod.name) 已消耗包含额度的 \(QuotaFormatter.percent(prod.usedPercent))")
    }

    @ViewBuilder
    private func quotaWindowRow(_ win: QuotaWindow, showExactTimes: Bool) -> some View {
        let compactLabel = QuotaFormatter.compactWindowLabel(win.name)
        let isLongLabel = compactLabel.count > 5
        let isExpired = win.isExpired(at: store.now)
        let pctColor = theme.statusColor(forPercent: win.remaining)
        let tooltip = "\(QuotaFormatter.quotaLabel(win.name)) · \(QuotaFormatter.percent(win.remaining)) 剩余 · \(QuotaFormatter.detailedResetLabel(win.reset, now: store.now))"

        VStack(alignment: .leading, spacing: 3) {
            if isExpired {
                HStack(spacing: 6) {
                    Text(compactLabel)
                        .font(.system(size: 11))
                        .foregroundStyle(theme.secondaryText)
                    Spacer(minLength: 4)
                    HStack(spacing: 4) {
                        Image(systemName: "clock.badge.exclamationmark")
                            .font(.system(size: 9.5))
                        Text("已到重置 · 等待刷新")
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundStyle(theme.warning)
                }
            } else if isLongLabel {
                VStack(alignment: .leading, spacing: 3) {
                    Text(compactLabel)
                        .font(.system(size: 10.5))
                        .foregroundStyle(theme.secondaryText)
                        .lineLimit(1)
                    HStack(spacing: 8) {
                        SmoothProgressBar(
                            percent: win.remaining,
                            color: pctColor,
                            trackColor: theme.trackBackground,
                            height: 5
                        )
                        Text(QuotaFormatter.percent(win.remaining))
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(pctColor)
                            .monospacedDigit()
                            .frame(width: 40, alignment: .trailing)
                        Text(QuotaFormatter.compactResetLabel(win.reset, now: store.now))
                            .font(.system(size: 10.5))
                            .foregroundStyle(theme.secondaryText)
                            .monospacedDigit()
                            .frame(width: 48, alignment: .trailing)
                    }
                }
            } else {
                HStack(spacing: 8) {
                    Text(compactLabel)
                        .font(.system(size: 11))
                        .foregroundStyle(theme.secondaryText)
                        .frame(width: 44, alignment: .leading)
                        .lineLimit(1)

                    SmoothProgressBar(
                        percent: win.remaining,
                        color: pctColor,
                        trackColor: theme.trackBackground,
                        height: 5
                    )

                    Text(QuotaFormatter.percent(win.remaining))
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(pctColor)
                        .monospacedDigit()
                        .frame(width: 40, alignment: .trailing)

                    Text(QuotaFormatter.compactResetLabel(win.reset, now: store.now))
                        .font(.system(size: 10.5))
                        .foregroundStyle(theme.secondaryText)
                        .monospacedDigit()
                        .frame(width: 48, alignment: .trailing)
                }
            }

            if showExactTimes && !isExpired {
                HStack(spacing: 6) {
                    if let exactDate = QuotaFormatter.exactResetDate(win.reset) {
                        Text("\(exactDate) 重置")
                            .monospacedDigit()
                    }
                    if let count = win.count, let limit = win.limit {
                        Text("· 剩余 \(QuotaFormatter.cleanNumber(count))/\(QuotaFormatter.cleanNumber(limit))")
                            .monospacedDigit()
                    }
                }
                .font(.system(size: 10))
                .foregroundStyle(theme.tertiaryText)
                .padding(.leading, isLongLabel ? 0 : 52)
            }
        }
        .help(tooltip)
    }

    // MARK: - Section 3: Antigravity · Gemini

    private var geminiSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionTitle(title: "Antigravity · Gemini", theme: theme)

            QuotaCard(theme: theme, paddingHorizontal: 0, paddingVertical: 2) {
                VStack(spacing: 0) {
                    ForEach(Array(sections.geminiAccounts.enumerated()), id: \.element.id) { index, item in
                        if index > 0 {
                            Rectangle()
                                .fill(theme.innerDivider)
                                .frame(height: 0.5)
                                .padding(.horizontal, 12)
                        }
                        geminiAccountRow(item)
                    }
                }
            }
        }
    }

    private func geminiAccountRow(_ item: IdentifiedSource) -> some View {
        let source = item.source
        let badges = QuotaFormatter.geminiBadges(for: source)
        let isExpanded = expandedIDs.contains(item.id)
        let isHovered = hoveredID == item.id
        let dotColor = theme.providerColor(kind: source.kind, title: source.title)
        let hasExpandableInfo = badges.contains { $0.reset != nil } || source.isSoftStaleError

        return Button {
            guard hasExpandableInfo else { return }
            withAnimation(.spring(response: 0.25, dampingFraction: 0.86)) {
                toggleExpanded(item.id)
            }
        } label: {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    ProviderDot(color: dotColor)
                    Text((source.account?.isEmpty == false) ? source.account! : source.title)
                        .font(.system(size: 11.5, weight: .medium))
                        .foregroundStyle(.primary)
                        .lineLimit(1)

                    if source.isSoftStaleError {
                        staleChip(for: source)
                    } else if isOutOfSync(source) {
                        outOfSyncTag(source.fetchedAt)
                    }

                    Spacer(minLength: 6)

                    if !badges.isEmpty {
                        HStack(spacing: 6) {
                            ForEach(badges.prefix(3)) { badge in
                                geminiBadgePill(badge)
                            }
                        }
                    }
                }

                // Overflow badges (e.g. extra unclassified windows beyond 3)
                if badges.count > 3 {
                    HStack(spacing: 6) {
                        ForEach(badges.dropFirst(3)) { badge in
                            geminiBadgePill(badge)
                        }
                    }
                    .padding(.leading, 12)
                }

                if let err = source.error, !source.hasDisplayData {
                    hardErrorBanner(
                        QuotaFormatter.errorMessage(for: err, kind: source.kind),
                        isNeutral: err == "polling_paused" || err == "polling_wait"
                    )
                    .padding(.leading, 12)
                }

                if isExpanded && hasExpandableInfo {
                    VStack(alignment: .leading, spacing: 3) {
                        if let err = source.error, source.isSoftStaleError {
                            inlineNotice(
                                QuotaFormatter.errorMessage(for: err, kind: source.kind),
                                staleTimestamp: source.isStale ? source.fetchedAt : nil,
                                isWarning: true
                            )
                        }
                        if badges.contains(where: { $0.reset != nil }) {
                            HStack(spacing: 10) {
                                ForEach(badges) { badge in
                                    if let reset = badge.reset {
                                        Text("\(badge.shortLabel) \(QuotaFormatter.compactResetLabel(reset, now: store.now)) (\(QuotaFormatter.exactResetDate(reset) ?? ""))")
                                            .font(.system(size: 10))
                                            .foregroundStyle(theme.tertiaryText)
                                            .monospacedDigit()
                                    }
                                }
                            }
                        }
                    }
                    .padding(.leading, 12)
                    .transition(.opacity)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(hasExpandableInfo && isHovered ? theme.drawerBackground : Color.clear)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            hoveredID = hovering ? item.id : (hoveredID == item.id ? nil : hoveredID)
        }
        .help(hasExpandableInfo ? "点击查看重置时间与同步详情" : "")
    }

    private func geminiBadgePill(_ badge: GeminiBadge) -> some View {
        let color = theme.statusColor(forPercent: badge.remaining)
        let isStandard = badge.shortLabel == "5h" || badge.shortLabel == "周"

        return HStack(spacing: 4) {
            Text(badge.shortLabel)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(theme.secondaryText)
            Text(QuotaFormatter.percent(badge.remaining))
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(color)
                .monospacedDigit()
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .frame(width: isStandard ? 72 : nil, alignment: .center)
        .background(
            Capsule(style: .continuous)
                .fill(color.opacity(theme.isDark ? 0.14 : 0.11))
        )
        .overlay(
            Capsule(style: .continuous)
                .strokeBorder(color.opacity(theme.isDark ? 0.24 : 0.22), lineWidth: 0.5)
        )
        .help("\(badge.fullLabel) · \(QuotaFormatter.percent(badge.remaining)) · \(QuotaFormatter.detailedResetLabel(badge.reset, now: store.now))")
    }

    // MARK: - Footer

    private var footerBar: some View {
        HStack(spacing: 8) {
            Text("工作日 09:00–22:00 · 10m 同步")
                .font(.system(size: 10.5))
                .foregroundStyle(theme.tertiaryText)
                .monospacedDigit()

            Spacer(minLength: 8)

            FooterActionButton(title: "设置", systemImage: "gearshape", theme: theme, action: onOpenConfig)
            FooterActionButton(title: "退出", systemImage: "power", theme: theme, action: onQuit)
        }
    }

    // MARK: - Shared Helpers

    /// Compact inline amber pill placed on the header/workspace row when stale cached data is still shown.
    /// Keeps card layout compact without inserting full-width warning lines; full reason lives in tooltip / expanded drawer.
    private func staleChip(for source: QuotaSource) -> some View {
        let code = source.error ?? ""
        let reason = QuotaFormatter.shortErrorReason(for: code, kind: source.kind)
        let fullMsg = QuotaFormatter.errorMessage(for: code, kind: source.kind)
        let timeStr = source.fetchedAt.map { QuotaFormatter.shortTimestamp($0, relativeTo: store.now) }
        let label = timeStr.map { "旧 · \($0)" } ?? reason
        let tooltip = timeStr.map { "\(fullMsg)（当前展示 \($0) 旧数据）" } ?? fullMsg

        return HStack(spacing: 3) {
            Image(systemName: "exclamationmark.circle.fill")
                .font(.system(size: 8.5))
            Text(label)
                .font(.system(size: 9.5, weight: .medium))
                .monospacedDigit()
        }
        .foregroundStyle(theme.warning)
        .padding(.horizontal, 5.5)
        .padding(.vertical, 2)
        .background(
            Capsule(style: .continuous)
                .fill(theme.warning.opacity(theme.isDark ? 0.13 : 0.11))
        )
        .overlay(
            Capsule(style: .continuous)
                .strokeBorder(theme.warning.opacity(theme.isDark ? 0.26 : 0.24), lineWidth: 0.5)
        )
        .help(tooltip)
    }

    /// Calm tinted callout banner used only when a source has NO displayable balance or quota window.
    private func hardErrorBanner(_ message: String, isNeutral: Bool) -> some View {
        let tint = isNeutral ? theme.secondaryText : theme.warning
        let fill = isNeutral ? theme.drawerBackground : theme.warning.opacity(theme.isDark ? 0.10 : 0.08)
        let border = isNeutral ? theme.innerDivider : theme.warning.opacity(theme.isDark ? 0.24 : 0.22)
        let icon = isNeutral ? "clock" : "exclamationmark.circle.fill"

        return HStack(spacing: 6) {
            Image(systemName: icon)
                .font(.system(size: 10))
                .foregroundStyle(tint)
            Text(message)
                .font(.system(size: 10.5))
                .foregroundStyle(isNeutral ? theme.secondaryText : .primary.opacity(0.88))
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5.5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(fill)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .strokeBorder(border, lineWidth: 0.5)
        )
    }

    private func inlineNotice(_ message: String, staleTimestamp: Double?, isWarning: Bool) -> some View {
        let fullText: String = {
            if let ts = staleTimestamp {
                return "\(message) · \(QuotaFormatter.shortTimestamp(ts, relativeTo: store.now)) 旧数据"
            }
            return message
        }()
        return HStack(spacing: 4) {
            Image(systemName: isWarning ? "exclamationmark.circle.fill" : "info.circle")
                .font(.system(size: 9.5))
            Text(fullText)
                .font(.system(size: 10.5))
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(isWarning ? theme.warning : theme.secondaryText)
    }

    private func isOutOfSync(_ source: QuotaSource) -> Bool {
        // Only flag genuinely outdated sources that missed an entire 10m cycle (> 20 min behind).
        guard let fetched = source.fetchedAt, let latest = sync.latestFetchedAt else { return false }
        return abs(latest.timeIntervalSince1970 - fetched) > 1200
    }

    @ViewBuilder
    private func outOfSyncTag(_ fetchedAt: Double?) -> some View {
        if let fetchedAt {
            Text(QuotaFormatter.shortTimestamp(fetchedAt, relativeTo: store.now))
                .font(.system(size: 9.5))
                .foregroundStyle(theme.tertiaryText)
                .monospacedDigit()
                .help("上次更新于 \(QuotaFormatter.shortTimestamp(fetchedAt, relativeTo: store.now))")
        }
    }

    private func toggleExpanded(_ id: String) {
        if expandedIDs.contains(id) {
            expandedIDs.remove(id)
        } else {
            expandedIDs.insert(id)
        }
    }
}

// MARK: - Interactive Controls

private struct RefreshIconButton: View {
    let isRefreshing: Bool
    let theme: QuotaTheme
    let action: () -> Void

    @State private var isHovered = false
    @State private var rotation: Double = 0

    var body: some View {
        Button(action: action) {
            Image(systemName: "arrow.clockwise")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(isRefreshing ? theme.accent : (isHovered ? .primary : theme.secondaryText))
                .rotationEffect(.degrees(rotation))
                .frame(width: 26, height: 26)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(isHovered ? theme.cardHoverBackground : theme.cardBackground)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .strokeBorder(theme.cardBorder, lineWidth: 0.5)
                )
        }
        .buttonStyle(.plain)
        .disabled(isRefreshing)
        .onHover { isHovered = $0 }
        .onChange(of: isRefreshing) { refreshing in
            if refreshing {
                withAnimation(.linear(duration: 0.9).repeatForever(autoreverses: false)) {
                    rotation = 360
                }
            } else {
                withAnimation(.easeOut(duration: 0.2)) {
                    rotation = 0
                }
            }
        }
        .help(isRefreshing ? "正在刷新额度…" : "立即刷新额度")
    }
}

private struct FooterActionButton: View {
    let title: String
    let systemImage: String
    let theme: QuotaTheme
    let action: () -> Void

    @State private var isHovered = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 3.5) {
                Image(systemName: systemImage)
                    .font(.system(size: 10))
                Text(title)
                    .font(.system(size: 11, weight: .medium))
            }
            .foregroundStyle(isHovered ? .primary : theme.secondaryText)
            .padding(.horizontal, 7)
            .padding(.vertical, 3.5)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(isHovered ? theme.neutralPillFill : Color.clear)
            )
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
    }
}
