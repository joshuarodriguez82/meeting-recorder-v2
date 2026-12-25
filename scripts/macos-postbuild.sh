#!/usr/bin/env bash
# Make sure the built .app's Info.plist carries our privacy-usage strings.
#
# Tauri merges src-tauri/Info.plist into the bundle, and this repeats it,
# because macOS refuses mic / calendar / Apple Events access when a string
# is missing: the app then fails on first use without prompting. The
# strings live in src-tauri/Info.plist and nowhere else. This script used
# to carry its own older wording and wrote it over the current one.
#
# Usage:
#   ./scripts/macos-postbuild.sh
#
# Re-run any time you rebuild. Idempotent — overwrites existing values.
# Walks every Meeting Recorder.app under target/ so it works for both
# native (target/release/bundle/macos/...) and target-prefixed
# (target/aarch64-apple-darwin/release/bundle/macos/...) builds, which
# matters in CI where we cross-compile for both Mac architectures.

set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "macos-postbuild.sh: not running on macOS, skipping." >&2
    exit 0
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE_PLIST="$REPO_ROOT/src-tauri/Info.plist"

# One per capability in src-tauri/Entitlements.plist. macOS 14 and later
# reads the "FullAccess" calendar string, macOS 12 and 13 the other one.
USAGE_KEYS=(
    NSMicrophoneUsageDescription
    NSCalendarsUsageDescription
    NSCalendarsFullAccessUsageDescription
    NSAppleEventsUsageDescription
)

inject() {
    local plist="$1"
    if [[ ! -f "$plist" ]]; then
        return 1
    fi
    echo "Patching $plist"
    local key text
    for key in "${USAGE_KEYS[@]}"; do
        text="$(/usr/bin/plutil -extract "$key" raw -o - "$SOURCE_PLIST")"
        /usr/bin/plutil -replace "$key" -string "$text" "$plist"
    done
    /usr/bin/plutil -replace LSUIElement -bool false "$plist"
    /usr/bin/plutil -replace NSHighResolutionCapable -bool true "$plist"
}

PATCHED=0
# Find every "Meeting Recorder.app" anywhere under src-tauri/target/ —
# covers default builds, target-triple builds (e.g. aarch64-apple-darwin),
# debug builds, and custom CARGO_TARGET_DIR setups.
while IFS= read -r -d '' bundle; do
    if inject "$bundle/Contents/Info.plist"; then
        PATCHED=$((PATCHED+1))
    fi
done < <(find "$REPO_ROOT/src-tauri/target" -type d -name "Meeting Recorder.app" -print0 2>/dev/null)

if [[ "$PATCHED" -eq 0 ]]; then
    echo "macos-postbuild.sh: no .app bundle found yet. Run \`npm run tauri build\` (or \`npx tauri build\`) first."
    exit 1
fi

echo "Done — patched $PATCHED bundle(s). macOS will prompt for mic / calendar / automation access on first use."
