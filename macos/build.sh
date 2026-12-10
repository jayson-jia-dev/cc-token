#!/bin/bash
# Build CCQuota.app (native macOS SwiftUI menu bar popover for cc-token).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_NAME="CCQuota"
BUILD_DIR="$SCRIPT_DIR/build"
APP_DIR="$BUILD_DIR/$APP_NAME.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RES_DIR="$CONTENTS_DIR/Resources"

ARCH="$(uname -m)"
TARGET="${ARCH}-apple-macosx13.0"
VERSION="$(python3 -c 'import re, pathlib; m = re.search(r"VERSION\s*=\s*\"([^\"]+)\"", pathlib.Path("'"$REPO_ROOT/cc-token.5m.py"'").read_text()); print(m.group(1) if m else "2.1.0")')"

mkdir -p "$MACOS_DIR" "$RES_DIR"

echo "Building $APP_NAME ($VERSION) for $TARGET..."
swiftc \
    -O \
    -target "$TARGET" \
    -framework AppKit \
    -framework SwiftUI \
    -framework Foundation \
    -framework Combine \
    "$SCRIPT_DIR/Sources/Models.swift" \
    "$SCRIPT_DIR/Sources/QuotaStore.swift" \
    "$SCRIPT_DIR/Sources/MenuBarRenderer.swift" \
    "$SCRIPT_DIR/Sources/DesignSystem.swift" \
    "$SCRIPT_DIR/Sources/QuotaPopoverView.swift" \
    "$SCRIPT_DIR/Sources/UsageView.swift" \
    "$SCRIPT_DIR/Sources/CCQuotaApp.swift" \
    -o "$MACOS_DIR/$APP_NAME"

# Bundle fallback copy of cc-token.5m.py inside Resources for standalone distribution.
cp "$REPO_ROOT/cc-token.5m.py" "$RES_DIR/cc-token.5m.py"
chmod +x "$RES_DIR/cc-token.5m.py"

cat > "$CONTENTS_DIR/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>zh_CN</string>
    <key>CFBundleExecutable</key>
    <string>$APP_NAME</string>
    <key>CFBundleIdentifier</key>
    <string>dev.jayson.cc-quota</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>$APP_NAME</string>
    <key>CFBundleDisplayName</key>
    <string>AI 额度</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$VERSION</string>
    <key>CFBundleVersion</key>
    <string>$VERSION</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST

# Ad-hoc sign so macOS Gatekeeper / LaunchServices runs cleanly locally.
codesign --force --deep --sign - "$APP_DIR" >/dev/null 2>&1 || true

echo "Built: $APP_DIR"

if [[ "${1:-}" == "--install" ]]; then
    DEST_DIR="$HOME/Applications"
    mkdir -p "$DEST_DIR"
    rm -rf "$DEST_DIR/$APP_NAME.app"
    cp -R "$APP_DIR" "$DEST_DIR/$APP_NAME.app"
    echo "Installed: $DEST_DIR/$APP_NAME.app"
fi
