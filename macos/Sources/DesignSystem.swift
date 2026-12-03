import SwiftUI

// MARK: - Adaptive macOS Design Tokens

struct QuotaTheme {
    let colorScheme: ColorScheme

    var isDark: Bool { colorScheme == .dark }

    var good: Color {
        isDark ? Color(red: 0.24, green: 0.85, blue: 0.62) : Color(red: 0.04, green: 0.56, blue: 0.38)
    }

    var warning: Color {
        isDark ? Color(red: 0.98, green: 0.76, blue: 0.26) : Color(red: 0.76, green: 0.45, blue: 0.02)
    }

    var danger: Color {
        isDark ? Color(red: 0.98, green: 0.46, blue: 0.46) : Color(red: 0.82, green: 0.16, blue: 0.16)
    }

    var accent: Color {
        isDark ? Color(red: 0.42, green: 0.68, blue: 1.0) : Color(red: 0.14, green: 0.42, blue: 0.88)
    }

    var cardBackground: Color {
        isDark ? Color.white.opacity(0.055) : Color.white.opacity(0.72)
    }

    var cardHoverBackground: Color {
        isDark ? Color.white.opacity(0.085) : Color.white.opacity(0.92)
    }

    var cardBorder: Color {
        isDark ? Color.white.opacity(0.095) : Color.black.opacity(0.08)
    }

    var innerDivider: Color {
        isDark ? Color.white.opacity(0.07) : Color.black.opacity(0.065)
    }

    var drawerBackground: Color {
        isDark ? Color.white.opacity(0.035) : Color.black.opacity(0.03)
    }

    var trackBackground: Color {
        isDark ? Color.white.opacity(0.11) : Color.black.opacity(0.085)
    }

    var neutralPillFill: Color {
        isDark ? Color.white.opacity(0.09) : Color.black.opacity(0.06)
    }

    var secondaryText: Color {
        isDark ? Color.white.opacity(0.58) : Color.black.opacity(0.55)
    }

    var tertiaryText: Color {
        isDark ? Color.white.opacity(0.40) : Color.black.opacity(0.40)
    }

    func statusColor(for severity: QuotaSeverity) -> Color {
        switch severity {
        case .good: return good
        case .warning: return warning
        case .danger: return danger
        }
    }

    func statusColor(forPercent value: Double) -> Color {
        statusColor(for: QuotaSeverity.forPercent(value))
    }

    func providerColor(kind: String, title: String) -> Color {
        let lower = title.lowercased()
        if kind == "gemini" || lower.contains("gemini") || lower.contains("antigravity") {
            return isDark ? Color(red: 0.30, green: 0.76, blue: 0.98) : Color(red: 0.05, green: 0.50, blue: 0.80)
        }
        if kind == "grok" || lower.contains("grok") {
            return isDark ? Color(white: 0.86) : Color(white: 0.24)
        }
        if kind == "kimi" || lower.contains("kimi") {
            return isDark ? Color(red: 0.67, green: 0.56, blue: 0.98) : Color(red: 0.45, green: 0.28, blue: 0.84)
        }
        if lower.contains("deepseek") {
            return isDark ? Color(red: 0.40, green: 0.66, blue: 1.0) : Color(red: 0.16, green: 0.44, blue: 0.86)
        }
        return isDark ? Color(red: 0.24, green: 0.84, blue: 0.66) : Color(red: 0.05, green: 0.56, blue: 0.42)
    }
}

// MARK: - Reusable Primitives

struct QuotaCard<Content: View>: View {
    let theme: QuotaTheme
    let paddingHorizontal: CGFloat
    let paddingVertical: CGFloat
    let isHighlighted: Bool
    @ViewBuilder let content: () -> Content

    init(
        theme: QuotaTheme,
        paddingHorizontal: CGFloat = 12,
        paddingVertical: CGFloat = 10,
        isHighlighted: Bool = false,
        @ViewBuilder content: @escaping () -> Content
    ) {
        self.theme = theme
        self.paddingHorizontal = paddingHorizontal
        self.paddingVertical = paddingVertical
        self.isHighlighted = isHighlighted
        self.content = content
    }

    var body: some View {
        content()
            .padding(.horizontal, paddingHorizontal)
            .padding(.vertical, paddingVertical)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .fill(isHighlighted ? theme.cardHoverBackground : theme.cardBackground)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .strokeBorder(theme.cardBorder, lineWidth: 0.5)
            )
    }
}

struct SmoothProgressBar: View {
    let percent: Double
    let color: Color
    let trackColor: Color
    var height: CGFloat = 5

    private var clampedFraction: CGFloat {
        CGFloat(max(0, min(1, percent / 100.0)))
    }

    var body: some View {
        GeometryReader { geo in
            let fillWidth = clampedFraction > 0
                ? max(height, geo.size.width * clampedFraction)
                : 0
            ZStack(alignment: .leading) {
                Capsule(style: .continuous)
                    .fill(trackColor)
                if fillWidth > 0 {
                    Capsule(style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [color.opacity(0.86), color],
                                startPoint: .leading,
                                endPoint: .trailing
                            )
                        )
                        .frame(width: min(geo.size.width, fillWidth))
                }
            }
        }
        .frame(height: height)
        .animation(.easeOut(duration: 0.3), value: percent)
    }
}

struct ProviderDot: View {
    let color: Color
    var size: CGFloat = 6.5

    var body: some View {
        Circle()
            .fill(color)
            .frame(width: size, height: size)
    }
}

struct PlanBadge: View {
    let text: String
    let theme: QuotaTheme

    var body: some View {
        Text(text)
            .font(.system(size: 9.5, weight: .semibold))
            .foregroundStyle(theme.secondaryText)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(
                Capsule(style: .continuous)
                    .fill(theme.neutralPillFill)
            )
    }
}

struct StatusPill: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.system(size: 9.5, weight: .semibold))
            .foregroundStyle(color)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(
                Capsule(style: .continuous)
                    .fill(color.opacity(0.14))
            )
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(color.opacity(0.26), lineWidth: 0.5)
            )
    }
}

struct SectionTitle: View {
    let title: String
    let theme: QuotaTheme

    var body: some View {
        Text(title)
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(theme.secondaryText)
            .padding(.horizontal, 2)
    }
}
