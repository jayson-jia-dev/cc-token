import Foundation

private var passed = 0
private var failed = 0

private func expect(_ condition: @autoclosure () -> Bool, _ message: String, file: StaticString = #file, line: UInt = #line) {
    if condition() {
        passed += 1
    } else {
        failed += 1
        fputs("FAIL [\(file):\(line)]: \(message)\n", stderr)
    }
}

private func expectEqual<T: Equatable>(_ actual: T, _ expected: T, _ message: String, file: StaticString = #file, line: UInt = #line) {
    if actual == expected {
        passed += 1
    } else {
        failed += 1
        fputs("FAIL [\(file):\(line)]: \(message) — expected \(expected), got \(actual)\n", stderr)
    }
}

// MARK: - Test Cases

func testPercentFormatting() {
    expectEqual(QuotaFormatter.percent(0), "0%", "zero percent")
    expectEqual(QuotaFormatter.percent(0.4), "<1%", "sub-one percent")
    expectEqual(QuotaFormatter.percent(99.4), "99+%", "over 99 percent")
    expectEqual(QuotaFormatter.percent(100), "100%", "full percent")
    expectEqual(QuotaFormatter.percent(88.56), "88.6%", "one decimal rounding")
    expectEqual(QuotaFormatter.percent(6.0), "6%", "integer strips trailing zero")
}

func testCurrencyFormatting() {
    expectEqual(QuotaFormatter.amount(183.472, unit: "USD"), "$183.47", "USD amount")
    expectEqual(QuotaFormatter.amount(22280.0, unit: "CNY"), "¥22,280.00", "CNY amount with comma")
    expectEqual(QuotaFormatter.compactCap(400.0, unit: "USD"), "$400", "whole USD cap")
    expectEqual(QuotaFormatter.compactCap(12.5, unit: "EUR"), "€12.50", "fractional EUR cap")
}

func testQuotaLabelAndResetFormatting() {
    expectEqual(QuotaFormatter.quotaLabel("Gemini Models · Five Hour Limit Remaining"), "5 小时 · Gemini", "gemini 5h label")
    expectEqual(QuotaFormatter.quotaLabel("Gemini Models · Weekly Limit Remaining"), "每周 · Gemini", "gemini weekly label")
    expectEqual(QuotaFormatter.compactWindowLabel("5 小时"), "5小时", "compact 5h")
    expectEqual(QuotaFormatter.compactWindowLabel("月度总额"), "月度", "compact month")
    expectEqual(QuotaFormatter.compactWindowLabel("代码评审 · 每周"), "代码评审 · 每周", "preserve code review prefix")

    let now = Date(timeIntervalSince1970: 1_700_000_000)
    expectEqual(QuotaFormatter.compactResetLabel(nil, now: now), "—", "nil reset")
    expectEqual(QuotaFormatter.compactResetLabel(1_699_999_000, now: now), "待刷新", "past reset")
    expectEqual(QuotaFormatter.compactResetLabel(1_700_000_000 + 2700, now: now), "45分钟", "minutes reset")
    expectEqual(QuotaFormatter.compactResetLabel(1_700_000_000 + 4 * 3600 + 32 * 60, now: now), "4时32分", "hours+min reset")
    expectEqual(QuotaFormatter.compactResetLabel(1_700_000_000 + 6 * 86400 + 2 * 3600, now: now), "6天2时", "days+hours reset")
}

func testDecodeGroupingAndHeadline() throws {
    let sampleJSON = """
    {
      "version": "2.0.10",
      "sources": [
        {
          "kind": "codex",
          "title": "Codex 订阅",
          "account": "15•••@gmail.com",
          "account_group": "grp-1",
          "workspace": "个人空间",
          "windows": [{"name": "每周", "remaining": 6.0, "reset": 1796791991.0}],
          "credits": 0.0,
          "fetched_at": 1796263672.0,
          "plan": "prolite",
          "cached": true
        },
        {
          "kind": "codex",
          "title": "Codex 订阅",
          "account": "15•••@gmail.com",
          "account_group": "grp-1",
          "workspace": "reolink 的工作空间",
          "windows": [
            {"name": "每周", "remaining": 86.0, "reset": 1796790521.0},
            {"name": "5 小时", "remaining": 100.0, "reset": 1796281672.0}
          ],
          "fetched_at": 1796263672.0,
          "plan": "team",
          "cached": true
        },
        {
          "kind": "codex",
          "title": "Codex-2 订阅",
          "account": "92•••@gmail.com",
          "account_group": "grp-2",
          "workspace": "个人空间",
          "windows": [{"name": "每周", "remaining": 38.0, "reset": 1796791988.0}],
          "fetched_at": 1796263673.0,
          "plan": "prolite",
          "cached": true
        },
        {
          "kind": "balance",
          "title": "Codex API",
          "windows": [],
          "remaining": 183.48,
          "limit": 400.0,
          "unit": "USD",
          "fetched_at": 1796263672.0
        },
        {
          "kind": "balance",
          "title": "DeepSeek API",
          "windows": [],
          "remaining": 22280.0,
          "limit": null,
          "unit": "CNY",
          "fetched_at": 1796263671.0
        },
        {
          "kind": "openai_costs",
          "title": "OpenAI API（个人）",
          "windows": [],
          "spent": 78.41,
          "remaining": 98.59,
          "limit": 100.0,
          "unit": "USD",
          "period": "2026-10-23",
          "expires": 1798732799.0,
          "grant_day": 23.0,
          "monthly_credit_usd": 100.0,
          "stop_at_remaining_usd": 1.0,
          "credit_note": "官方账单按日汇总 · 数据可能延迟",
          "fetched_at": 1796263672.0
        },
        {
          "kind": "kimi",
          "title": "Kimi Code 订阅",
          "windows": [
            {"name": "月度总额", "remaining": 88.56, "reset": 1798357372.0},
            {"name": "5 小时", "remaining": 100.0, "reset": 1796272971.0}
          ],
          "fetched_at": 1796263671.0
        },
        {
          "kind": "grok",
          "title": "Grok 订阅",
          "account": "15•••@gmail.com",
          "plan": "SuperGrok",
          "windows": [
            {"name": "每周", "remaining": 79.0, "reset": 1796836737.0}
          ],
          "products": [
            {"name": "GrokBot", "used_percent": 21.0}
          ],
          "fetched_at": 1796263674.0
        },
        {
          "kind": "gemini",
          "title": "Gemini · Antigravity",
          "account": "92•••@gmail.com",
          "windows": [
            {"name": "Gemini Models · Weekly Limit Remaining", "remaining": 78.96, "reset": 1796792128.0},
            {"name": "Gemini Models · Five Hour Limit Remaining", "remaining": 96.99, "reset": 1796281213.0}
          ],
          "fetched_at": 1796263675.0
        }
      ]
    }
    """
    let payload = try JSONDecoder().decode(QuotaPayload.self, from: Data(sampleJSON.utf8))
    let sections = QuotaFormatter.buildSections(from: payload.sources)

    expectEqual(sections.balanceCards.count, 2, "two standard balances")
    expectEqual(sections.openAICosts.count, 1, "one OpenAI cost card")
    expectEqual(sections.subscriptionGroups.count, 4, "four subscription groups (Codex grouped, Codex-2, Kimi, Grok)")
    expectEqual(sections.geminiAccounts.count, 1, "one Gemini account")

    let grokGroup = sections.subscriptionGroups[3]
    expectEqual(grokGroup.title, "Grok", "strips 订阅 suffix for Grok")
    expectEqual(grokGroup.members[0].source.displayPlan, "SuperGrok", "preserves SuperGrok tier")
    expectEqual(grokGroup.members[0].source.safeProducts.count, 1, "decodes GrokBot product usage")
    expectEqual(grokGroup.members[0].source.safeProducts[0].name, "GrokBot", "GrokBot name decoded")
    expectEqual(grokGroup.members[0].source.safeProducts[0].usedPercent, 21.0, "GrokBot used_percent decoded")

    let firstGroup = sections.subscriptionGroups[0]
    expect(firstGroup.isMultiWorkspace, "Codex grp-1 has two workspaces")
    expectEqual(firstGroup.title, "Codex", "strips 订阅 suffix")
    expectEqual(firstGroup.members[0].source.displayPlan, "Pro", "prolite maps to Pro")
    expectEqual(firstGroup.members[1].source.displayPlan, "Business", "team maps to Business")

    let sortedReolink = QuotaFormatter.sortedSubscriptionWindows(firstGroup.members[1].source.safeWindows)
    expectEqual(sortedReolink[0].name, "5 小时", "5 hour window sorts before weekly")

    let badges = QuotaFormatter.geminiBadges(for: sections.geminiAccounts[0].source)
    expectEqual(badges.count, 2, "two gemini badges")
    expectEqual(badges[0].shortLabel, "5h", "5h badge comes first")
    expectEqual(badges[1].shortLabel, "周", "weekly badge comes second")

    let now = Date(timeIntervalSince1970: 1796264000.0)
    expectEqual(QuotaFormatter.menuBarHeadline(sources: payload.sources, now: now), "Codex 6% · Kimi 88.6%", "headline matches Python rules")

    let metrics = QuotaFormatter.menuBarMetrics(sources: payload.sources, now: now)
    expectEqual(metrics.map(\.key), ["C", "G", "K", "A"], "4-provider menu bar order C/G/K/A")
    expectEqual(metrics[0].percent, 86.0, "Codex uses healthiest workspace (reolink 86% over personal 6% and Codex-2 38%)")
    expectEqual(metrics[1].percent, 79.0, "Grok weekly remaining")
    expectEqual(metrics[2].percent, 88.56, "Kimi limiting remaining")
    expectEqual(metrics[3].percent, 78.96, "Gemini limiting remaining")
    expectEqual(QuotaFormatter.integerPercent(88.56), "89%", "integer percent rounds cleanly")
    expectEqual(QuotaFormatter.integerPercent(0.4), "<1%", "integer sub-one percent")
    expectEqual(QuotaFormatter.integerPercent(99.6), "99%", "integer cap under 100")
    expect(QuotaFormatter.menuBarTooltip(metrics: metrics, isRefreshing: false).contains("Grok 79%"), "tooltip lists Grok")
    expect(QuotaFormatter.menuBarTooltip(metrics: metrics, isRefreshing: true).hasPrefix("正在刷新"), "tooltip shows refreshing state")

    let rules = QuotaFormatter.openAIRules(for: sections.openAICosts[0].source)
    expectEqual(rules.count, 3, "three OpenAI rules generated")
    expect(rules[0].contains("23") && rules[0].contains("$100"), "grant rule formatted")
}

func testErrorPausedStoppedAndExpiredHandling() throws {
    let json = """
    {
      "version": "2.0.10",
      "sources": [
        {
          "kind": "codex",
          "title": "Codex 订阅",
          "account": "ab•••@test.dev",
          "windows": [{"name": "每周", "remaining": 50.0, "reset": 1000.0}],
          "error": "network_error",
          "stale": true,
          "paused": true,
          "fetched_at": 900.0
        },
        {
          "kind": "openai_costs",
          "title": "OpenAI API（个人）",
          "windows": [],
          "spent": 99.5,
          "remaining": 0.5,
          "limit": 100.0,
          "unit": "USD",
          "query_stopped": "balance",
          "error": "auth_error",
          "fetched_at": 900.0
        }
      ]
    }
    """
    let payload = try JSONDecoder().decode(QuotaPayload.self, from: Data(json.utf8))
    let now = Date(timeIntervalSince1970: 1500.0)

    expect(payload.sources[0].safeWindows[0].isExpired(at: now), "expired window detected")
    expectEqual(QuotaFormatter.menuBarHeadline(sources: payload.sources, now: now), "AI 额度", "expired window excluded from headline")
    expectEqual(QuotaFormatter.errorMessage(for: "auth_error", kind: "openai_costs"), "Admin Key 无效或无权读取组织费用", "OpenAI auth error copy")
    expectEqual(QuotaFormatter.queryStoppedMessage(for: payload.sources[1]), "余额不足 · 已停止查询", "query stopped message")

    let pausedSummary = QuotaFormatter.globalSyncSummary(sources: payload.sources, isRefreshing: false, loadError: nil, now: now)
    expectEqual(pausedSummary.severity, .paused, "paused global summary")
    expect(pausedSummary.text.contains("非查询时段"), "paused text shown")

    let refreshingSummary = QuotaFormatter.globalSyncSummary(sources: payload.sources, isRefreshing: true, loadError: nil, now: now)
    expectEqual(refreshingSummary.severity, .refreshing, "refreshing overrides paused")

    let errSummary = QuotaFormatter.globalSyncSummary(sources: payload.sources, isRefreshing: false, loadError: "查询超时", now: now)
    expectEqual(errSummary.severity, .warning, "load error surfaced")
    expect(errSummary.text.contains("查询超时"), "load error text preserved")

    // Verify soft stale error vs hard empty error classification and header summary
    let mixedJSON = """
    {
      "version": "2.1.0",
      "sources": [
        {
          "kind": "balance",
          "title": "Codex API",
          "remaining": 179.42,
          "limit": 400.0,
          "unit": "USD",
          "fetched_at": 2000.0
        },
        {
          "kind": "openai_costs",
          "title": "OpenAI API（个人）",
          "remaining": 98.59,
          "limit": 100.0,
          "spent": 78.41,
          "unit": "USD",
          "error": "network_error",
          "stale": true,
          "fetched_at": 1500.0
        },
        {
          "kind": "codex",
          "title": "Codex 订阅",
          "workspace": "个人空间",
          "windows": [{"name": "每周", "remaining": 2.0, "reset": 9999.0}],
          "error": "network_error",
          "stale": true,
          "fetched_at": 1500.0
        },
        {
          "kind": "kimi",
          "title": "Kimi Code 订阅",
          "windows": [],
          "error": "token_expired"
        }
      ]
    }
    """
    let mixed = try JSONDecoder().decode(QuotaPayload.self, from: Data(mixedJSON.utf8))
    expect(!mixed.sources[0].isSoftStaleError && !mixed.sources[0].isHardError, "healthy source has no error")
    expect(mixed.sources[1].isSoftStaleError && !mixed.sources[1].isHardError, "stale source with balance is soft error")
    expect(mixed.sources[2].isSoftStaleError && !mixed.sources[2].isHardError, "stale source with windows is soft error")
    expect(!mixed.sources[3].isSoftStaleError && mixed.sources[3].isHardError, "empty expired source is hard error")

    let staleOnly = QuotaFormatter.globalSyncSummary(sources: Array(mixed.sources.prefix(3)), isRefreshing: false, loadError: nil, now: Date(timeIntervalSince1970: 2100.0))
    expectEqual(staleOnly.severity, .warning, "stale sources mark header warning")
    expect(staleOnly.text.contains("2 项沿用旧数据"), "header summarizes stale count")
    expect((staleOnly.detailTooltip ?? "").contains("OpenAI API"), "header tooltip lists affected sources")

    let mixedSummary = QuotaFormatter.globalSyncSummary(sources: mixed.sources, isRefreshing: false, loadError: nil, now: Date(timeIntervalSince1970: 2100.0))
    expectEqual(mixedSummary.severity, .warning, "mixed errors mark header warning")
    expect(mixedSummary.text.contains("3 项异常"), "header summarizes total abnormal count")
}

func testSeverityThresholds() {
    expectEqual(QuotaSeverity.forPercent(10), .danger, "10% is danger")
    expectEqual(QuotaSeverity.forPercent(10.1), .warning, "10.1% is warning")
    expectEqual(QuotaSeverity.forPercent(25), .warning, "25% is warning")
    expectEqual(QuotaSeverity.forPercent(25.1), .good, "25.1% is good")
}

func testUsagePayloadDecodingAndAggregation() throws {
    let json = """
    {"version":"2.1.2","generated_at":1796890000,"window_days":90,"sources":[
      {"id":"codex:a","kind":"codex","name":"Codex","home":"/tmp/a","last_activity":1796890000,
       "days":{"2026-12-09":{"input":100,"cached":20,"output":10,"reasoning":1,"total":110,"requests":2},
               "2026-12-01":{"input":5,"cached":0,"output":1,"reasoning":0,"total":6,"requests":1}}}
    ],"errors":[]}
    """
    let payload = try JSONDecoder().decode(UsagePayload.self, from: Data(json.utf8))
    expectEqual(payload.sources.count, 1, "usage source count")
    expectEqual(payload.windowDays, 90, "usage window")
    let calendar = Calendar.current
    let start = calendar.date(from: DateComponents(year: 2026, month: 12, day: 8))!
    let counters = payload.sources[0].counters(from: start, calendar: calendar)
    expectEqual(counters.requests, 2, "only days inside the range are summed")
    expectEqual(counters.total, 110, "usage total inside the range")
    expectEqual(counters.input, 100, "usage input inside the range")
    expectEqual(UsageFormatter.compactTokens(1_500_000_000), "1.5B", "compact token formatting")
}

@main
struct QuotaTestsRunner {
    static func main() {
        do {
            testPercentFormatting()
            testCurrencyFormatting()
            testQuotaLabelAndResetFormatting()
            try testDecodeGroupingAndHeadline()
            try testErrorPausedStoppedAndExpiredHandling()
            testSeverityThresholds()
            try testUsagePayloadDecodingAndAggregation()
        } catch {
            failed += 1
            fputs("UNEXPECTED ERROR: \(error)\n", stderr)
        }

        print("Swift QuotaTests: \(passed) passed, \(failed) failed")
        exit(failed == 0 ? 0 : 1)
    }
}
