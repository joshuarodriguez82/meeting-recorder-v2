#!/usr/bin/env bash
# Ad-hoc sign a built .app, with its entitlements and a requirement that
# names the app, not the build.
#
# Usage:
#   ./scripts/macos-sign.sh "path/to/Meeting Recorder.app"
#
# A script, not workflow steps, so the pull-request check can run it on a
# stub app: a mistake here would otherwise first show in a release.
#
# --requirements: without it every build is identified by its own hash,
# and macOS silently drops the Calendar / Mic / Apple Events permissions
# the user granted to the previous version. The switch in System Settings
# stays on, but the running app is told NotDetermined. Matching on the
# identifier keeps the grant across updates.
#
# --entitlements: re-signing discards what the app was signed with before,
# so leaving this out strips every entitlement. That costs nothing while
# the app has no hardened runtime, and everything the day it gets one,
# which notarization requires: no microphone, no calendar, no JIT for the
# Python libraries.
#
# This is still an ad-hoc signature (no Apple Developer cert, no
# notarization). Users still get the "damaged" Gatekeeper warning on first
# launch and need the workaround in the release notes. With a certificate,
# `--sign -` becomes `--sign "Developer ID Application: ..."`.

set -euo pipefail

APP="${1:?usage: macos-sign.sh path/to/App.app}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENTITLEMENTS="$REPO_ROOT/src-tauri/Entitlements.plist"
IDENTIFIER="com.joshuarodriguez.meeting-recorder"

codesign --force --deep --sign - \
    --entitlements "$ENTITLEMENTS" \
    --identifier "$IDENTIFIER" \
    --requirements "=designated => identifier \"$IDENTIFIER\"" \
    "$APP"

REQUIREMENT="$(codesign -d -r- "$APP" 2>&1)"
if [[ "$REQUIREMENT" != *"identifier \"$IDENTIFIER\""* ]]; then
    echo "ERROR: the signed app is not identified by $IDENTIFIER:" >&2
    echo "$REQUIREMENT" >&2
    exit 1
fi

SIGNED="$(codesign -d --entitlements - --xml "$APP" 2>/dev/null)"
KEYS="$(sed -n 's/.*<key>\(.*\)<\/key>.*/\1/p' "$ENTITLEMENTS")"
for key in $KEYS; do
    if [[ "$SIGNED" != *"$key"* ]]; then
        echo "ERROR: the signed app lacks the entitlement $key" >&2
        exit 1
    fi
done

echo "Signed $APP as $IDENTIFIER with $(wc -w <<<"$KEYS" | tr -d ' ') entitlements."
