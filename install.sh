#!/bin/bash
# cc-token installer and updater. Existing credentials and configuration stay local.
set -euo pipefail
REPO="https://raw.githubusercontent.com/jayson-jia-dev/cc-token/main"
PLUGIN_NAME="cc-token.5m.py"
VERSION="2.1.0"

retire_legacy_plugins() {
    local plugin_dir="$1" archive_root="$2" archive=""
    local old
    for old in "$plugin_dir"/cc-token-stats.5m.py "$plugin_dir"/cc-token-stats.5m.py.* \
               "$plugin_dir"/cc-token-status.5m.py "$plugin_dir"/cc-token-status.5m.py.* \
               "$plugin_dir"/cc-token.5m.py.*; do
        [ -f "$old" ] || continue
        if [ -z "$archive" ]; then
            archive=$(mktemp -d "$archive_root/retired-plugins.XXXXXX")
        fi
        mv "$old" "$archive/"
    done
}

if [ ! -d /Applications/SwiftBar.app ]; then
    echo "Install SwiftBar first: brew install --cask swiftbar"
    exit 1
fi
PLUGIN_DIR=$(defaults read com.ameba.SwiftBar PluginDirectory 2>/dev/null || true)
PLUGIN_DIR=${PLUGIN_DIR:-"$HOME/Library/Application Support/SwiftBar/plugins"}
mkdir -p "$PLUGIN_DIR"
TMP_PLUGIN=$(mktemp "$PLUGIN_DIR/.cc-token.download.XXXXXX")
TMP_SUM=$(mktemp "$PLUGIN_DIR/.cc-token.checksum.XXXXXX")
trap 'rm -f "$TMP_PLUGIN" "$TMP_SUM"' EXIT
curl -q -fsS --proto '=https' --max-time 30 "$REPO/$PLUGIN_NAME" -o "$TMP_PLUGIN"
curl -q -fsS --proto '=https' --max-time 30 "$REPO/checksum.sha256" -o "$TMP_SUM"
EXPECTED=$(awk 'NR==1 {print $1}' "$TMP_SUM")
ACTUAL=$(shasum -a 256 "$TMP_PLUGIN" | awk '{print $1}')
if [ "$EXPECTED" != "$ACTUAL" ]; then
    echo "Checksum mismatch; existing plugin has been preserved."
    exit 1
fi
python3 - "$TMP_PLUGIN" <<'PY'
from pathlib import Path
import sys
compile(Path(sys.argv[1]).read_text(), sys.argv[1], 'exec')
PY
chmod +x "$TMP_PLUGIN"
mv "$TMP_PLUGIN" "$PLUGIN_DIR/$PLUGIN_NAME"
CONFIG_DIR="$HOME/.config/cc-token"
mkdir -p "$CONFIG_DIR"
retire_legacy_plugins "$PLUGIN_DIR" "$CONFIG_DIR"
if [ ! -f "$CONFIG_DIR/config.json" ]; then
    (umask 077; printf '%s\n' '{"balance_endpoints": [], "codex_homes": [], "kimi": {}, "gemini": {}}' > "$CONFIG_DIR/config.json")
fi
if ! defaults read com.ameba.SwiftBar PluginDirectory >/dev/null 2>&1; then
    defaults write com.ameba.SwiftBar PluginDirectory -string "$PLUGIN_DIR"
fi
# Background launch does not take keyboard focus or open a browser.
open -g -a SwiftBar
open -g 'swiftbar://refreshplugin?name=cc-token.5m.py'
echo "cc-token $VERSION installed. Config: $CONFIG_DIR/config.json"
