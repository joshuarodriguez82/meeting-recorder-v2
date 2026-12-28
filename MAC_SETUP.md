# Meeting Recorder — macOS Setup

This document is the complete checklist for getting Meeting Recorder
running on a fresh Mac. It mirrors the Windows install path in `README.md`
but covers the Mac-specific pieces (system audio, EventKit permissions,
code signing, etc.).

**You need an Apple Silicon Mac (M1 or later).** The backend needs PyTorch
2.6, which has no Intel Mac build. macOS 13 or later is recommended: it
records system audio without a driver. The app opens on macOS 12 too (the
Tauri bundle's `minimumSystemVersion` is `12.0`), where you need BlackHole.

**To install a released version** you need only step 3 (Python), then the
`.zip` from Releases and [First launch](#first-launch). The other steps
are for building from source.

## What you need to install on this MacBook

In install order:

1. **Xcode Command Line Tools** — for the C compiler that some Python
   wheels (numpy, scipy, soundfile) need to fall back to if a precompiled
   wheel isn't published for your exact CPU+OS combo.
   ```sh
   xcode-select --install
   ```

2. **Homebrew** — package manager. If you've never installed it:
   ```sh
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
   It installs into `/opt/homebrew`, where the app looks.

3. **Python 3.12**:
   ```sh
   brew install python@3.12
   ```
   The app looks for 3.12 first, then 3.13, at the Homebrew and python.org
   locations and on PATH.

4. **Node.js 20+** and **Rust** — for building the app from source:
   ```sh
   brew install node
   brew install rustup-init && rustup-init -y
   ```
   (Only for building from source.)

5. **macOS 12 only: BlackHole 2ch** — virtual audio loopback driver. Without
   it, macOS 12 can only record your microphone, not the other participants.
   macOS 13 and later don't need it.
   ```sh
   brew install blackhole-2ch
   ```
   Then **reboot** so the driver loads. (One-time only.)

Importing audio and video files needs nothing extra: the decoder comes with
the backend.

## Build the app

```sh
git clone https://github.com/joshuarodriguez82/meeting-recorder-v2.git
cd meeting-recorder-v2

# 1. Backend venv + Python deps (5–10 min, mostly torch).
#    NOTE: use `python3.12`, NOT `python3`. The stock macOS `python3` is
#    Apple's 3.9, which can't install modern numpy or torch. setup.py
#    itself will bail with an explanation if you get this wrong.
python3.12 setup.py

# 2. Frontend deps + Rust toolchain initial compile
npm install

# 3. Build the .app (3–5 min first time). Not the .dmg: that step drives
#    Finder by script and fails without a desktop session.
npx tauri build --bundles app

# 4. Make sure the privacy texts are in the app's Info.plist. Tauri merges
#    them from src-tauri/Info.plist; without them macOS refuses mic,
#    calendar and Apple Events access without asking.
./scripts/macos-postbuild.sh
```

After this you have `src-tauri/target/release/bundle/macos/Meeting Recorder.app`.
Drag it into `/Applications` (or run it from where it is — Mac doesn't care).

## First launch

1. **Bypass Gatekeeper.** The build isn't signed yet, so macOS refuses
   a regular double-click with "damaged and can't be opened." Two ways
   around it; pick whichever's easier.

   **Easier — System Settings:** Double-click the app, dismiss the
   warning, then go to **System Settings → Privacy & Security**. Scroll
   to Security, click **Open Anyway** next to the Meeting Recorder
   blocked-app message, double-click the app again, click Open.

   **Faster — Terminal:**
   ```sh
   cd ~/Downloads
   unzip -o Meeting.Recorder_*_universal.zip
   mv "Meeting Recorder.app" /Applications/
   xattr -cr "/Applications/Meeting Recorder.app"
   open "/Applications/Meeting Recorder.app"
   ```

   The older right-click → Open trick stopped working on recent macOS
   (Sequoia / Sonoma); don't bother with it.

   To update, quit the app and delete the old one from Applications before
   you move the new one in. Your recordings and settings are kept elsewhere.

2. **Wait for the backend to be built.** On first launch the app makes its
   own Python environment and downloads what it needs (`python3.12 -m venv`,
   then `pip install -r requirements-mac.txt`), which takes several
   minutes. The window opens immediately but API calls will fail
   with "backend not ready" until pip finishes. Tail
   `~/Library/Application Support/MeetingRecorder/bootstrap.log` to watch.

   **After an update** the app installs what the new version needs by
   itself. If a feature still says that something isn't installed, quit the
   app and have the environment built again:

   ```sh
   rm -rf ~/Library/Application\ Support/MeetingRecorder/.venv
   # then open the app (several minutes while pip rebuilds)
   ```

3. **Grant permissions when prompted:**
   - **Microphone** — required for any recording. macOS prompts on the
     first `sd.InputStream.start()`.
   - **Screen & System Audio Recording** (macOS 13+) — needed to record the
     other participants. macOS prompts at the first recording with system
     audio; stop and restart that recording once you have allowed it.
   - **Calendar (EventKit)** — needed for the Upcoming Meetings panel.
     macOS prompts at the first launch. Allow full access: "Add Events Only"
     lets the app read nothing.
   - **Automation → Mail / Outlook** — needed for follow-up email drafts.
     macOS prompts on the first AppleScript send.

   If you accidentally deny any of these, re-enable them in
   **System Settings → Privacy & Security** → Microphone / Screen & System
   Audio Recording / Calendars / Automation. Permissions are bound to the bundle ID
   `com.joshuarodriguez.meeting-recorder`.

4. **Paste API keys.** Open Settings inside the app and add:
   - Anthropic API key (`sk-ant-api03-…`)
   - HuggingFace token (`hf_…`)
   then click Save Settings. Same instructions as the Windows README.

## Audio routing for system-audio capture

### macOS 13 or later — no routing needed (recommended)

On the Record tab, set **System Audio** to **System audio — all apps (no
BlackHole needed)**. The app records whatever your Mac plays, through any
output — built-in speakers, Bluetooth headphones, USB or HDMI — with no
BlackHole and no Multi-Output Device. Switching headphones mid-meeting
doesn't break it.

The first recording asks for **Screen & System Audio Recording**
permission. Allow it, or turn it on later under **System Settings →
Privacy & Security → Screen & System Audio Recording**, then stop and
restart the recording. Only audio is kept.

### macOS 12, or if you prefer BlackHole

To capture what the other meeting participants are saying (not just your
voice), route system audio through BlackHole. Two ways:

### Option A — Multi-Output Device (recommended, you can still hear audio)

1. Open **Audio MIDI Setup** (already installed; in Applications →
   Utilities).
2. Click the `+` button bottom-left → **Create Multi-Output Device**.
3. In the right pane, tick BOTH:
   - your normal output (Built-in Speakers, AirPods, etc. — first)
   - **BlackHole 2ch**
4. Right-click the new "Multi-Output Device" in the list → **Use This
   Device For Sound Output**.
5. In Meeting Recorder's Record view → System Audio dropdown, pick
   **BlackHole 2ch**.

Audio still plays through your speakers/headphones AND gets piped to
BlackHole, which Meeting Recorder records.

### Option B — BlackHole only (silent monitoring)

Set BlackHole 2ch as your default output directly. You won't hear anything
from your speakers, but recording works. Useful if you're only listening
through a separate headset on a different output.

## Auto-launch on login (optional)

Turn on "Launch on login" under Settings → Recording & Co-Pilot → Workflow.
It installs a LaunchAgent at
`~/Library/LaunchAgents/com.joshuarodriguez.meeting-recorder.plist`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| App launches then immediately quits | Check `~/Library/Application Support/MeetingRecorder/rust.log` and `backend.log`. Most likely: the bootstrap couldn't find Python 3.12 — install it via `brew install python@3.12`. |
| Mic recording is silent | System Settings → Privacy & Security → Microphone → toggle Meeting Recorder on. Then quit and relaunch. |
| Upcoming Meetings panel always empty | Same screen → Calendars → toggle on. Confirm in Calendar.app that you actually have meetings scheduled (the app reads whatever Calendar.app sees). |
| Only my voice was recorded | Record tab → System Audio → **System audio — all apps**, and allow **Screen & System Audio Recording** in System Settings → Privacy & Security. Then stop and restart the recording. |
| BlackHole doesn't appear in System Audio dropdown | After `brew install blackhole-2ch`, you must reboot. Driver loads at boot. |
| Follow-up drafts didn't appear in Mail | First time: System Settings → Privacy & Security → Automation → Meeting Recorder → toggle Mail (and/or Microsoft Outlook) on. Re-run the action. |
| "App is damaged and can't be opened" | Gatekeeper quarantine bit on an unsigned build. See [First launch](#first-launch) — either System Settings → Privacy & Security → Open Anyway, OR `xattr -cr "/Applications/Meeting Recorder.app"` then re-launch. |
| A feature says a package isn't installed | Quit the app, delete `~/Library/Application Support/MeetingRecorder/.venv`, and open it again: the backend is built anew. |
| `npm run tauri dev` opens window but mic permissions never prompt | Dev-mode binary doesn't have the patched Info.plist. Build the release `.app` once with the steps above and run that — once permissions are granted to the bundle ID, dev-mode runs inherit them. |
| pip install fails on `lightning==2.6.1` (Apple Silicon) | Make sure `xcode-select --install` finished. If you have multiple Xcode versions, run `sudo xcode-select -s /Applications/Xcode.app/Contents/Developer` to point at the full Xcode. |

## Code signing and notarization (when you want to distribute)

Right now the build is unsigned, which is why first-launch needs the
Open Anyway / `xattr` workaround. To distribute to other Macs without
that step:

1. Get an Apple Developer ID Application certificate from
   developer.apple.com (paid Apple Developer account, $99/yr).
2. In `scripts/macos-sign.sh`, which signs the release build, replace
   `--sign -` with `--sign "Developer ID Application: Your Name (TEAMID)"`
   and add `--options runtime --timestamp`, which notarization requires.
3. Build and sign, zip the app, notarize the zip, then staple the ticket to
   the app and zip it again:
   ```sh
   APP="src-tauri/target/release/bundle/macos/Meeting Recorder.app"
   npx tauri build --bundles app
   ./scripts/macos-postbuild.sh     # changes Info.plist, so before signing
   ./scripts/macos-sign.sh "$APP"
   ditto -c -k --keepParent "$APP" MeetingRecorder.zip
   xcrun notarytool submit MeetingRecorder.zip \
     --apple-id YOUR_APPLE_ID --team-id TEAMID --password APP_SPECIFIC_PASSWORD \
     --wait
   xcrun stapler staple "$APP"
   ditto -c -k --keepParent "$APP" MeetingRecorder.zip
   ```
4. Distribute that zip. First launch on any Mac becomes a regular
   double-click.

These steps have not been run for this app yet.

That step isn't required for personal use on this MacBook.
