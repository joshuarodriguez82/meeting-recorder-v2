# Meeting Recorder — Android companion (v3.0.0)

On-the-go mic recording for Android that drops `session_<id>.m4a` +
`session_<id>.json` into the **same OneDrive folder the desktop app
reads**, so you record on your phone and Process on your PC later. No
backend, no login — pure file sync, exactly like the desktop's
cross-device flow.

## What it does — and the one thing it can't

- **Personal / in-person recording**: device mic, foreground service, so
  it keeps recording with the screen off or the phone in a pocket.
- **Teams / Zoom calls in the car**: put the call on **speakerphone or
  car speakers**. The phone mic then captures both you *and* the far-end
  voice coming out of the speaker. This is the only thing that works for
  them — **Android forbids any app from tapping another app's call audio**,
  and Teams/Zoom additionally opt out of screen/audio capture. Held to your
  ear or on a Bluetooth headset, only your side is recorded.
- **Cellular calls (beta)**: an optional accessibility service tries to
  record both sides of an ordinary phone call. Whether it can depends on
  the phone; the app says which source it was given.
- **Tagging**: name, client, project (auto-completed from
  `client_configs.json` + existing synced sessions), and notes that feed
  the AI summary on the PC.
- **Reliable sync**: a finished recording goes into a durable local
  queue and only leaves once both files are confirmed in the OneDrive
  folder. Failed or interrupted writes (no space, revoked folder grant, app
  killed) are tried again when the app is opened and every minute while it
  is open. After 8 tries it stops, and the recording stays in the queue.
  Same-named files are overwritten, so there are no `... (1).m4a`
  duplicates.

Not in v3.0: **calendar-driven auto-record on the phone**. The desktop
already auto-records from the calendar; the phone toggle is present but
disabled until the next build.

## Architecture

```
mobile/
  src/                    # React + Vite UI (Record / Recordings / Settings)
    native/recorder.ts    # typed bridge to the Kotlin plugin (+ browser stub)
    lib/session.ts        # builds the EXACT desktop Session.to_dict() JSON
    lib/store.ts          # folder grant, defaults, durable sync queue
    lib/sync.ts           # queue drain, synced-folder reads
  android-overlay/        # custom native code (source of truth)
    java/.../RecorderPlugin.kt     # SAF + recording control + folder reads
    java/.../RecordingService.kt   # foreground service owning MediaRecorder
    java/.../MainActivity.kt       # registers the app-local plugin
    java/.../CallAccessibilityService.kt # cellular call recording (beta)
    java/.../RecordingPrefs.kt     # settings the services share
    res/                           # strings and service declarations
  scripts/apply-android-overlay.mjs# injects the above into cap-generated android/
```

`android/` is **build output** (gitignored). It's regenerated from
`android-overlay/` by `apply-android-overlay.mjs` so there's a single
source of truth and `cap sync` can never clobber the native code.

## Build the APK

Run the **Android** workflow (`.github/workflows/android.yml`) by hand: it
builds `assembleDebug` and leaves the APK as a downloadable artifact. A
`v*.*.*` tag that a person pushes also attaches
`Meeting.Recorder_<version>_android.apk` to the GitHub Release. Releases
made with the Release workflow **don't include an APK**; the last one that
has it is v2.14.0.

Locally (needs Node 20+, JDK 21, Android SDK):

```sh
cd mobile
npm install
npm run android:apk
# → android/app/build/outputs/apk/debug/app-debug.apk
```

`npm run dev` runs the UI in a desktop browser using a `MediaRecorder`
fallback (recording works; "sync" triggers downloads). Good for
iterating on the UI without a device; it does **not** exercise the
foreground service or SAF.

## Install on the phone (sideload)

The APK is debug-signed (installable, no Play Store, no Apple-style
Gatekeeper). On the phone:

1. Download the `.apk` (or transfer it over).
2. Tap it. Android asks to allow your browser/file manager to "install
   unknown apps" — allow it, then install.
3. Open the app → **Settings → Pick OneDrive folder**. In the system
   picker, browse into the **OneDrive** provider and select the *same*
   folder the desktop's Recordings Folder points at (e.g.
   `OneDrive/MeetingRecorder`). Grant mic + notification permissions.
4. Record. Recordings sync via the OneDrive app; the PC picks them up
   and you run **Process** there as usual.

## How the desktop picks these up

The desktop lists every `session_*.json` in its Recordings Folder and in
its Session Archive, so phone recordings show up under Sessions.

The phone writes `audio_path` as the bare name `session_<id>.m4a`, and the
desktop looks for that name next to the JSON. Processing makes a WAV of it in
the Recordings Folder, because telling speakers apart can't read an `.m4a`.
The `.m4a` stays until the meeting is deleted. Audio cleanup removes one in the
Recordings Folder, but only after its meeting was processed.
