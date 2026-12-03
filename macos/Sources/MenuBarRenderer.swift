import AppKit
import Foundation

/// Draws crisp, appearance-adaptive Retina images for NSStatusBarButton across all MenuBarStyle presets.
enum MenuBarRenderer {
    static let barHeight: CGFloat = 22

    static func makeStatusImage(
        metrics: [MenuBarMetric],
        style: MenuBarStyle,
        isRefreshing: Bool
    ) -> NSImage {
        if metrics.isEmpty {
            return makeFallbackImage(isRefreshing: isRefreshing)
        }
        switch style {
        case .compactGrid:
            return makeCompactGridImage(metrics: metrics, isRefreshing: isRefreshing)
        case .miniBars:
            return makeMiniBarsImage(metrics: metrics, isRefreshing: isRefreshing)
        case .singleLine:
            return makeSingleLineImage(metrics: metrics, isRefreshing: isRefreshing)
        }
    }

    // MARK: - Appearance-Adaptive Semantic Colors

    private static func isDarkCurrentDrawing() -> Bool {
        let best = NSAppearance.currentDrawing().bestMatch(from: [.darkAqua, .aqua])
        return best == .darkAqua
    }

    private static func valueColor(for severity: QuotaSeverity, isDark: Bool) -> NSColor {
        switch severity {
        case .good:
            return .labelColor
        case .warning:
            return isDark
                ? NSColor(srgbRed: 0.99, green: 0.78, blue: 0.28, alpha: 1.0)
                : NSColor(srgbRed: 0.74, green: 0.43, blue: 0.00, alpha: 1.0)
        case .danger:
            return isDark
                ? NSColor(srgbRed: 1.00, green: 0.45, blue: 0.45, alpha: 1.0)
                : NSColor(srgbRed: 0.84, green: 0.14, blue: 0.14, alpha: 1.0)
        }
    }

    private static func drawLeadingSymbol(isRefreshing: Bool, at origin: NSPoint, size: CGFloat = 12.5) {
        let candidates = isRefreshing
            ? ["arrow.triangle.2.circlepath", "arrow.clockwise"]
            : ["gauge.with.dots.needle.50percent", "gauge.medium", "gauge"]
        let color = NSColor.labelColor.withAlphaComponent(0.86)
        let config = NSImage.SymbolConfiguration(pointSize: size, weight: .medium)
            .applying(NSImage.SymbolConfiguration(paletteColors: [color]))
        var resolved: NSImage? = nil
        for name in candidates {
            if let img = NSImage(systemSymbolName: name, accessibilityDescription: "AI 额度")?.withSymbolConfiguration(config) {
                resolved = img
                break
            }
        }
        guard let symbol = resolved else { return }
        let drawSize = symbol.size
        let y = (barHeight - drawSize.height) / 2.0
        symbol.draw(in: NSRect(x: origin.x, y: y, width: drawSize.width, height: drawSize.height))
    }

    // MARK: - Style 1: Compact 2x2 Grid (Default)

    private static func makeCompactGridImage(metrics: [MenuBarMetric], isRefreshing: Bool) -> NSImage {
        let items = Array(metrics.prefix(4))
        let cols = items.count > 2 ? 2 : 1
        let rows = items.count == 1 ? 1 : 2
        let iconArea: CGFloat = 18
        let colWidth: CGFloat = 34
        let colGap: CGFloat = 7
        let rightPad: CGFloat = 2
        let totalWidth = iconArea + CGFloat(cols) * colWidth + CGFloat(max(0, cols - 1)) * colGap + rightPad

        let image = NSImage(size: NSSize(width: totalWidth, height: barHeight), flipped: false) { _ in
            let isDark = isDarkCurrentDrawing()
            drawLeadingSymbol(isRefreshing: isRefreshing, at: NSPoint(x: 1, y: 0), size: 12.0)

            let keyFont = NSFont.systemFont(ofSize: 8.5, weight: .semibold)
            let valFont = NSFont.monospacedDigitSystemFont(ofSize: 9.0, weight: .semibold)
            let keyColor = NSColor.labelColor.withAlphaComponent(isDark ? 0.58 : 0.55)

            for (index, metric) in items.enumerated() {
                let row: Int
                let col: Int
                if cols == 2 {
                    row = index / 2   // 0 = top (C, G), 1 = bottom (K, A)
                    col = index % 2
                } else {
                    row = index
                    col = 0
                }

                let cellX = iconArea + CGFloat(col) * (colWidth + colGap)
                let cellY: CGFloat
                if rows == 1 {
                    cellY = 5.5
                } else {
                    cellY = (row == 0) ? 11.2 : 1.0
                }

                let keyStr = NSAttributedString(
                    string: metric.key,
                    attributes: [.font: keyFont, .foregroundColor: keyColor]
                )
                keyStr.draw(at: NSPoint(x: cellX, y: cellY + 0.3))

                let valText = QuotaFormatter.integerPercent(metric.percent)
                let valStr = NSAttributedString(
                    string: valText,
                    attributes: [
                        .font: valFont,
                        .foregroundColor: valueColor(for: metric.severity, isDark: isDark)
                    ]
                )
                let valSize = valStr.size()
                let valX = cellX + colWidth - valSize.width
                valStr.draw(at: NSPoint(x: valX, y: cellY))
            }
            return true
        }
        image.isTemplate = false
        return image
    }

    // MARK: - Style 2: Minimal Vertical Level Bars

    private static func makeMiniBarsImage(metrics: [MenuBarMetric], isRefreshing: Bool) -> NSImage {
        let items = Array(metrics.prefix(4))
        let barW: CGFloat = 3.5
        let gap: CGFloat = 2.5
        let trackH: CGFloat = 13.0
        let leftPad: CGFloat = isRefreshing ? 17.0 : 4.0
        let rightPad: CGFloat = 4.0
        let barsWidth = CGFloat(items.count) * barW + CGFloat(max(0, items.count - 1)) * gap
        let totalWidth = leftPad + barsWidth + rightPad

        let image = NSImage(size: NSSize(width: totalWidth, height: barHeight), flipped: false) { _ in
            let isDark = isDarkCurrentDrawing()
            if isRefreshing {
                drawLeadingSymbol(isRefreshing: true, at: NSPoint(x: 1, y: 0), size: 11.5)
            }

            let trackY = (barHeight - trackH) / 2.0
            let trackColor = NSColor.labelColor.withAlphaComponent(isDark ? 0.22 : 0.18)

            for (idx, metric) in items.enumerated() {
                let x = leftPad + CGFloat(idx) * (barW + gap)
                let trackRect = NSRect(x: x, y: trackY, width: barW, height: trackH)
                let trackPath = NSBezierPath(roundedRect: trackRect, xRadius: barW / 2, yRadius: barW / 2)
                trackColor.setFill()
                trackPath.fill()

                let clamped = CGFloat(max(0, min(1, metric.percent / 100.0)))
                let fillH = clamped > 0 ? max(barW, trackH * clamped) : 0
                if fillH > 0 {
                    let fillRect = NSRect(x: x, y: trackY, width: barW, height: fillH)
                    let fillPath = NSBezierPath(roundedRect: fillRect, xRadius: barW / 2, yRadius: barW / 2)
                    let fillCol: NSColor = (metric.severity == .good)
                        ? NSColor.labelColor.withAlphaComponent(0.90)
                        : valueColor(for: metric.severity, isDark: isDark)
                    fillCol.setFill()
                    fillPath.fill()
                }
            }
            return true
        }
        image.isTemplate = false
        return image
    }

    // MARK: - Style 3: Single-Line Ultra-Compact

    private static func makeSingleLineImage(metrics: [MenuBarMetric], isRefreshing: Bool) -> NSImage {
        let items = Array(metrics.prefix(4))
        let keyFont = NSFont.systemFont(ofSize: 10.5, weight: .medium)
        let valFont = NSFont.monospacedDigitSystemFont(ofSize: 11.0, weight: .semibold)
        let sepFont = NSFont.systemFont(ofSize: 10.5, weight: .regular)

        let iconArea: CGFloat = 19
        var measuredWidth: CGFloat = iconArea
        let sepSample = (" · " as NSString).size(withAttributes: [.font: sepFont]).width
        for (idx, metric) in items.enumerated() {
            if idx > 0 { measuredWidth += sepSample }
            let kW = ((metric.key + " ") as NSString).size(withAttributes: [.font: keyFont]).width
            let vW = (QuotaFormatter.integerPercent(metric.percent) as NSString).size(withAttributes: [.font: valFont]).width
            measuredWidth += kW + vW
        }
        measuredWidth += 2

        let image = NSImage(size: NSSize(width: ceil(measuredWidth), height: barHeight), flipped: false) { _ in
            let isDark = isDarkCurrentDrawing()
            drawLeadingSymbol(isRefreshing: isRefreshing, at: NSPoint(x: 1, y: 0), size: 12.5)

            let keyColor = NSColor.labelColor.withAlphaComponent(0.62)
            let sepColor = NSColor.labelColor.withAlphaComponent(0.35)
            let baselineY: CGFloat = 4.2
            var cursorX: CGFloat = iconArea

            for (idx, metric) in items.enumerated() {
                if idx > 0 {
                    let sep = NSAttributedString(string: " · ", attributes: [.font: sepFont, .foregroundColor: sepColor])
                    sep.draw(at: NSPoint(x: cursorX, y: baselineY))
                    cursorX += sep.size().width
                }
                let kStr = NSAttributedString(string: metric.key + " ", attributes: [.font: keyFont, .foregroundColor: keyColor])
                kStr.draw(at: NSPoint(x: cursorX, y: baselineY))
                cursorX += kStr.size().width

                let vStr = NSAttributedString(
                    string: QuotaFormatter.integerPercent(metric.percent),
                    attributes: [.font: valFont, .foregroundColor: valueColor(for: metric.severity, isDark: isDark)]
                )
                vStr.draw(at: NSPoint(x: cursorX, y: baselineY - 0.2))
                cursorX += vStr.size().width
            }
            return true
        }
        image.isTemplate = false
        return image
    }

    // MARK: - Fallback (Loading / Empty)

    private static func makeFallbackImage(isRefreshing: Bool) -> NSImage {
        let font = NSFont.systemFont(ofSize: 11.5, weight: .medium)
        let text = isRefreshing ? "刷新中…" : "AI 额度"
        let textW = (text as NSString).size(withAttributes: [.font: font]).width
        let totalWidth = ceil(19 + textW + 2)
        let image = NSImage(size: NSSize(width: totalWidth, height: barHeight), flipped: false) { _ in
            drawLeadingSymbol(isRefreshing: isRefreshing, at: NSPoint(x: 1, y: 0), size: 12.5)
            let str = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: NSColor.labelColor])
            str.draw(at: NSPoint(x: 19, y: 4.0))
            return true
        }
        image.isTemplate = false
        return image
    }
}
