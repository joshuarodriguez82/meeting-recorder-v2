# Meeting Recorder v2

AI-powered meeting recorder — transcribes meetings, identifies speakers, and extracts summaries, action items, requirements, and decisions. Runs natively on **Windows** and **macOS**.

**Native desktop app** built with Tauri + Rust for the shell, Next.js + React + [Cloudscape](docs/design/README.md) for the UI, and a Python FastAPI sidecar wrapping all the heavy lifting (Whisper, Pyannote, Claude).

## Download (Windows)

Prebuilt installers are published under [**Releases**](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases). Pick one:

- **`Meeting Recorder_X.Y.Z_x64-setup.exe`** — NSIS installer, double-click to install. Creates a Start Menu shortcut and uninstaller.
- **`Meeting Recorder_X.Y.Z_x64_en-US.msi`** — MSI installer, for IT-managed / Group Policy deploys.

**Install [Python 3.12](https://www.python.org/downloads/) first.** The app does not carry its own: on first launch it uses yours to build the backend, which downloads PyTorch and takes several minutes. Then add your API keys and accept the HuggingFace model terms: see [First-run setup](#first-run-setup) below.

## Download (macOS)

Prebuilt builds are published under
[**Releases**](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases).
macOS ships as a **ditto-zipped `.app`** (not a `.dmg` — Tauri's DMG
packaging is unreliable on the CI runner):

- `Meeting.Recorder_X.Y.Z_universal.zip`

**You need an Apple Silicon Mac (M1 or later).** The app itself is a
universal build and opens on Intel, but its backend needs PyTorch 2.6,
which has no Intel Mac build, so nothing can be recorded there.

**Install Python 3.12 first** (`brew install python@3.12`): on first
launch the app uses it to build the backend, which takes several minutes.

(GitHub Actions writes spaces as dots in the artifact filename — the
app's display name is still "Meeting Recorder".)

### Bypassing Gatekeeper on first launch

The build is **not signed/notarized** (no Apple Developer cert yet),
so macOS flags it as *"damaged and can't be opened"* on first launch.
This isn't real damage — it's the quarantine attribute your browser
added. Pick whichever path is easier; both work.

#### Path A: System Settings (no Terminal)

1. Double-click the `.zip` in Finder — Archive Utility auto-extracts
   it to `Meeting Recorder.app`.
2. Drag `Meeting Recorder.app` to **/Applications**.
3. Double-click it. macOS refuses with the "damaged" warning —
   **dismiss it**.
4. Open **System Settings → Privacy & Security**, scroll to Security,
   and click **Open Anyway** next to "Meeting Recorder was blocked".
5. Double-click the app again, then click **Open**.

That's it — macOS trusts the app on every subsequent launch.

#### Path B: Terminal

```sh
cd ~/Downloads
unzip -o Meeting.Recorder_*_universal.zip
mv "Meeting Recorder.app" /Applications/
xattr -cr "/Applications/Meeting Recorder.app"
open "/Applications/Meeting Recorder.app"
```

The proper long-term fix is Apple Developer ID signing + notarization;
until that's set up, the steps above are the install path. **Windows
users** can ignore all of this — just run the `.msi`/`.exe`.

### First-run setup (after install)

You still need:

1. **API keys** (Anthropic + HuggingFace) entered in Settings — same as
   Windows; see [First-run setup](#first-run-setup) below.
2. **System audio:** on macOS 13 or later, choose **System audio — all
   apps (no BlackHole needed)** on the Record tab and allow **Screen &
   System Audio Recording** when macOS asks. Only macOS 12 needs the
   BlackHole driver — see
   [MAC_SETUP.md → Audio routing](./MAC_SETUP.md#audio-routing-for-system-audio-capture).

## Build from source (macOS)

If you want to hack on the code, build from source. The full walkthrough
(permissions, audio, notarization) lives in
**[MAC_SETUP.md](./MAC_SETUP.md)**.
Short version:

```sh
xcode-select --install                    # C compiler
brew install python@3.12 node
brew install rustup-init && rustup-init -y

git clone https://github.com/joshuarodriguez82/meeting-recorder-v2.git
cd meeting-recorder-v2
python3.12 setup.py                       # backend venv (5–10 min). Use python3.12, NOT python3.
npm install
npx tauri build --bundles app             # the .dmg step fails without a desktop session
./scripts/macos-postbuild.sh              # makes sure the privacy texts are in Info.plist
```

The `.app` is in `src-tauri/target/release/bundle/macos/`. Open it, grant
the permissions macOS asks for, and paste your API keys in Settings.

Mac feature parity vs. Windows:
- Mic recording: ✅ Core Audio via sounddevice
- System audio: ✅ built in on macOS 13+ (ScreenCaptureKit), through any output including Bluetooth; via BlackHole 2ch on macOS 12
- Calendar (Upcoming Meetings panel): ✅ EventKit (reads iCloud, Exchange/Outlook for Mac, Google — anything synced into Calendar.app)
- Follow-up email drafts: ✅ Mail.app and Outlook for Mac via AppleScript, .eml fallback
- Auto-launch on login: ✅ LaunchAgent plist
- All AI features (Whisper / Pyannote / Claude / OpenAI-compatible): ✅ identical
- GPU acceleration: speaker identification uses the Apple GPU by itself; Whisper runs on the CPU

## Architecture

```
┌────────────────────────────────────────────────────────┐
│   Tauri shell (Rust) — Windows .exe / macOS .app       │
│  ┌──────────────────────────────────────────────────┐  │
│  │  Next.js + React + Cloudscape                    │  │
│  │  ↳ Live transcript panel (SSE, during recording) │  │
│  │  ↳ Cross-meeting Q&A with citations (SSE)        │  │
│  └──────────────────────────────────────────────────┘  │
│       HTTP @ 127.0.0.1:17645 (another port if taken)    │
│  ┌──────────────────────────────────────────────────┐  │
│  │  Python FastAPI sidecar                          │  │
│  │  ↳ Whisper transcription (post-stop, canonical)  │  │
│  │  ↳ LiveTranscriber (speech chunks up to 8 s)     │  │
│  │  ↳ Pyannote speaker diarization                  │  │
│  │  ↳ Speaker fingerprinting (cross-session match)  │  │
│  │  ↳ Sentence-transformers semantic index (local)  │  │
│  │  ↳ Anthropic / OpenAI-compat summaries +         │  │
│  │    action items + requirements + decisions       │  │
│  │  ↳ Calendar + email — Outlook COM (Win) or       │  │
│  │    EventKit + Mail.app/AppleScript (Mac)         │  │
│  └──────────────────────────────────────────────────┘  │
│                                                         │
│  Secrets → config.env, readable by your account only,   │
│            and a copy in the OS keychain                │
└────────────────────────────────────────────────────────┘
```

## Use it from your AI assistant

The archive is reachable from AI tools through two local doors. In the
app: **Settings → Templates & Integrations → AI assistant
access** — turn it on once, pick your tool, and the app writes that
tool's config for you. Full detail in
**[docs/ai-integrations.md](docs/ai-integrations.md)**.

**Every tool is configured separately, and it only works in tools
running on this machine.** Setting up Claude Code does not set up Claude
Desktop. claude.ai in a browser and Claude on a phone cannot reach it at
all — they run on someone else's computers, and this is a program on
your disk talking to `127.0.0.1`. What a tool returns goes to the model
your assistant uses, as anything you paste into it does.

- **MCP server** (`mcp-server/`) — MCP is an open protocol, so the same
  server works with Claude Desktop, Claude Code, Cursor, VS Code
  (Cline / Continue), Zed, Windsurf and any other MCP client. Tools:
  semantic search across transcripts and Knowledge Folder documents,
  cited Q&A, outstanding commitments (overdue first), client and meeting
  listings, single-meeting fetch, and the AI Context Hub project of a
  client.
- **HTTP + OpenAPI** — the backend serves a full OpenAPI 3 spec at
  `/openapi.json`, for anything that doesn't speak MCP.

Both require the desktop app to be running and authenticate with the
local backend token. The MCP server only reads. The HTTP API is the
app's own: whoever has the token can also change and delete meetings.

The card reports when an AI assistant last called the app, so "did my
setup work?" is answerable without guessing.

**Role guides:** account managers have one at
**[docs/account-managers.md](docs/account-managers.md)** — which
template protects what, which live co-pilot lens to use, and the
questions worth asking the assistant afterwards.

## Send meetings to the AI Context Hub

The AI Context Hub is a shared memory for AI tools. Connected, the app
sends each processed meeting there, so an assistant that never saw this
computer knows what was agreed.

**Set it up once** under **Settings → Templates & Integrations → AI
Context Hub**: the hub's address, a personal access token from the hub
(Connect AIs → Advanced: access tokens), and a workspace ID if you don't
want your personal workspace. Then **Connect**.

- **What is sent:** the meeting's title and times, the summary, decisions,
  open questions, open action items and the names of who was there.
  **Never** the transcript, the audio or an attendee's email address (one
  written in a summary or action item goes with it). A summary that is too long for one hub record
  is shortened there and stays whole in the app.
- **Where it goes:** each client gets its own hub project, created the
  first time one of its meetings is sent. Meetings without a client are
  not sent.
- **Your own action items** are assigned to you on the hub. Someone else's
  carries their name and is assigned to nobody, because the hub sends an
  assignee a notice for each task.
- **When:** after a meeting is processed. A changed meeting corrects its
  record. **Send past meetings** sends the whole library and shows how far
  it is, what did not arrive and why.
- **Your edits count:** a record you edited or deleted on the hub is left
  as it is, and the app never deletes anything there.
- **It reads back too:** Prep Brief and the Live Co-Pilot use what the
  client's hub project says.

The hub address travels with your recordings folder; the token stays in
this computer's keychain.

## Features

### Recording
- **Captures mic + system audio** via WASAPI loopback (Win) or ScreenCaptureKit (macOS 13+; BlackHole on 12). Works with headphones.
- **Live transcript panel** — what is said appears next to the recording controls while you record, a sentence or so at a time (8 seconds at most). Toggle off in Settings → Recording & Co-Pilot → Workflow on slow machines; the canonical post-stop transcript runs regardless.
- **Live Co-Pilot** (optional) — keeps a board of questions to ask, risks and follow-ups during the call, from the live transcript, with your main AI provider or a free local one
- **Long recordings** — streams to disk. A recording stops after 4 hours unless you change the hard cap; warnings and auto-stop after silence or past the meeting's end are in Settings → Recording & Co-Pilot → Auto-stop
- **Conference room mode** — for a laptop in the middle of a table: the mic only, with speakers told apart by voice
- **Echo cancellation** (experimental) — for calls on open speakers
- **Import** — video, audio, and Teams / Zoom transcripts (`.vtt`, `.srt`, `.docx`) from Sessions → Import Recording
- **Auto device discovery** with host-API fallback — if WASAPI refuses the mic, the backend silently retries under MME → DirectSound → WDM-KS before giving up
- **Persistent device selection** — mic and loopback choices saved by name, survive reboots and USB re-plugs
- **Calendar-driven start** — click a meeting from Upcoming Meetings to pre-fill the name + attendees
- **Screenshots** — capture any monitor mid-recording (multi-monitor picker); shots are saved with the meeting, fed to Claude as visual context for the summary, and browsable on the session's Screenshots tab
- **Wallclock-anchored merge** — mic and loopback streams are time-stamped on first frame and aligned by absolute timing, not sample-count heuristics. Reduces speaker drift on long recordings.

### AI extraction
- **Multi-provider** — native Anthropic SDK (default) or any OpenAI-compatible endpoint (OpenRouter, Groq, Gemini, Ollama, LM Studio, vLLM). Switch in Settings; same prompts on either side.
- **Summary** — template-aware. Eighteen built-ins across three audiences: **pre-sales** (General, Requirements Gathering, Design Review, Sprint Planning, Stakeholder Update), **delivery** (Delivery Kickoff, Technical Working Session, UAT & Defect Triage, Go-Live Readiness, Hypercare Review, Change Request Scoping) and **account management** (Qualification Call, Executive Briefing, Solution Demo, Pricing & Commercial, Account Review / QBR, Competitive Displacement, Sales-to-Delivery Handoff). Every one is editable, hideable and restorable, and your own templates sit alongside them
- **Action Items** — owner, task, due date, decisions, open questions
- **Requirements** — FR/NFR tables with priority and owner
- **Decisions** — auto-generated ADR log (Decided, Rationale, Alternatives, Owner, Impact)
- **Meeting Prep Brief** — pre-meeting brief from prior meetings tagged to the same client/project
- **Default model:** Claude Haiku 5.5. With an API key, Settings lists every model the key can use; Custom takes any model id.

### Knowledge base
- **Sessions** — full history, bulk process, delete, click any row to open the session dialog
- **Session Detail dialog** — inline audio player, editable tags, rename speakers with one click, run any AI extraction on the fly
- **Follow-Ups** — action items aggregated across every meeting, filterable by status/client/owner/text
- **Commitments** — who promised what to whom, by when, with the quote it comes from; overdue first
- **Decisions** — ADR-style decision log, list + detail pane
- **Insights** — analytics and open loops across all meetings
- **Today** (optional tab) — a daily briefing from your calendar and what is still open
- **Knowledge Base** — one tab for both halves of retrieval (it replaced the separate Search and Ask tabs). Results render as you type, free and with no AI call, in either Keyword or Semantic mode; session hits open the session, Knowledge Folder document hits show their name, client and path.
  - **Semantic search** — type a phrase and get hits where the wording differs but the meaning matches. Powered by a local 22 MB sentence-transformer (MiniLM-L6); the index is computed on this machine.
  - **Cross-meeting answers** — press **Answer** and the same query and scope go to the LLM, which streams back a synthesized response with inline citations like `[ABC123 @ 12:34]` that jump to the source session. Explicit by design: it is the only action here that costs money, so it never fires automatically. Follow-ups continue in the same thread; a stream can be cancelled mid-flight.
- **Clients + nested Projects** — Projects live inside Clients (one-to-many). Client dashboard shows a chip row of its projects; click a chip to drill into just that project's meetings. AI-assisted tagging suggests which meetings belong to a given client.
- **Engagements** — per-client (optionally per-project) register that rolls every meeting's requirements, decisions, action items, and open questions into one deduped, provenance-tagged view, and exports it to a hand-editable Excel workbook. Re-export after each meeting regenerates the same file in place, carrying your Status/Notes columns forward and adding a "Changes since last export" sheet.

### Speakers
- **Automatic naming** — speakers who introduce themselves ("Hi, I'm Sarah") or are addressed by name are auto-labeled and their voiceprint saved, with no manual tagging
- **Cross-session fingerprinting** — rename a speaker once (e.g. SPEAKER_01 → "Jane Roe") and the embedding is saved. Future meetings auto-label her without re-tagging.
- **Known Speakers UI** — manage the roster from Settings: rename, delete, or merge two profiles that ended up as separate entries. All local, stored as JSON.

### Workflow
- **Auto-process after stop (on by default)** — full transcribe → speakers → summary → action items → decisions → requirements → commitments chain runs automatically when you hit Stop
- **Auto-refreshing views** — Follow-Ups / Commitments / Decisions update when you open the tab or return to the app, so freshly-processed calls show up without a reload
- **Auto-draft follow-up email** — after processing, a draft to each person who has something to do: Outlook (Win), or Mail.app / Outlook for Mac
- **Launch on startup** — optional. Windows: Startup folder shortcut. macOS: LaunchAgent plist.
- **Retention policy** — automatic + manual cleanup of old audio WAVs, separate thresholds for processed/unprocessed, across the main folder **and** every client Designated Folder (including orphaned copies whose session was deleted). Transcripts/summaries never deleted.
- **In-app updates** — checks GitHub Releases. On Windows, Download fetches the installer, compares it with the SHA-256 GitHub publishes, and runs it. On a Mac it opens the `.zip` in your browser
- **More than one computer** — record to a local folder on each and set **Session Archive** to a folder your cloud client keeps in sync: transcripts and results travel, audio does not. **Cloud Mirror** copies finished text into a folder per client
- **Export diagnostics** — Settings → Data & Diagnostics makes one zip for a bug report, with keys and tokens left out

### Security
- **API keys** — kept in `config.env` in your user folder, which only your account can read, with a copy in the OS keychain (Windows Credential Manager or macOS Keychain). The file is plain text: the keychain alone lost keys when an unsigned app was updated. The AI Context Hub token is in the keychain only.
- **Local by default** — every model that can run locally does (Whisper, Pyannote, sentence-transformers, speaker fingerprints), and audio is sent to no online service. Transcript text goes to the AI provider you picked for summaries, answers and the Live Co-Pilot (or nowhere, with Ollama or LM Studio). If you connect the AI Context Hub, summaries go there.
- The full security model, with file paths, is in **[SECURITY.md](./SECURITY.md)**.

### Calendar
- **Upcoming Meetings** panel pulled from Outlook (Win) / EventKit (Mac) on launch, or from Outlook on the web with the [Chrome extension](./chrome-extension) where desktop Outlook isn't available
- **Click to expand any meeting** — attendees, the invite agenda/body, and a one-click **Join meeting** button (link auto-detected). The agenda also feeds the AI prep brief. Loaded lazily so the list stays fast.
- **Auto-record** — starts recording at a meeting's scheduled time (skips all-day events; requires a Teams/Zoom/Meet/Webex/etc. link). Per-meeting **No auto** toggle permanently excludes a meeting/series. Auto-stop is silence + overrun aware and isn't fooled by you muting yourself.
- **Popup notifications** 2 min before a scheduled meeting starts
- **Real attendee names/emails** resolved from Exchange (no raw directory codes)
- **Fast** — calendar is pre-warmed at startup, per-day + upcoming scans cached, and Exchange resource / shared calendars are skipped automatically

### Performance
- Backend is responsive within ~500 ms of launch; AI models load lazily on first use
- Every blocking call (Outlook COM, audio device enumeration, disk I/O for session list) runs off the asyncio event loop so one slow endpoint never stalls the others
- Calendar and audio devices are cached in-memory with in-flight dedup — concurrent callers share a single COM round-trip

## Prerequisites

### Windows

- Windows 10/11. For the calendar and email drafts on this computer: **Classic Outlook**, not New Outlook. Without it, use the Chrome extension
- Python 3.12 — [python.org](https://www.python.org/downloads/)
- Node.js 20+ — [nodejs.org](https://nodejs.org/)
- Rust (rustup) — [rustup.rs](https://rustup.rs/)
- Microsoft WebView2 Runtime (already on Windows 11)
- NVIDIA GPU recommended for Whisper transcription (CPU works, slower)

### macOS

- An Apple Silicon Mac with macOS 12 Monterey or later (13 or later to record system audio without BlackHole)
- Calendar.app set up with whichever calendars you care about (iCloud,
  Exchange / Outlook for Mac, Google) — Meeting Recorder reads through
  Calendar.app, not directly from the providers
- Xcode Command Line Tools (`xcode-select --install`)
- Homebrew, Python 3.12, Node 20+, Rust — see
  [MAC_SETUP.md](./MAC_SETUP.md) for the exact commands

## Install & build from source

Most users should just download the installer from [Releases](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases). Build from source only if you're hacking on the code.

```powershell
# 1. Clone
git clone https://github.com/joshuarodriguez82/meeting-recorder-v2.git
cd meeting-recorder-v2

# 2. Backend venv + dependencies (takes 5-10 min)
py -3.12 setup.py

# 3. Frontend + Rust dependencies
npm install

# 4. Build the release .exe + installers (takes 3-5 min first time)
npx tauri build

# 5. (Optional) Create a desktop shortcut to the portable exe
python make_shortcut.py
```

After this you have:
- `src-tauri/target/release/meeting-recorder.exe` — single portable executable
- `src-tauri/target/release/bundle/nsis/Meeting Recorder_X.Y.Z_x64-setup.exe` — NSIS installer (ships in Releases)
- `src-tauri/target/release/bundle/msi/Meeting Recorder_X.Y.Z_x64_en-US.msi` — MSI installer (ships in Releases)

Double-click either installer to install, or run the portable exe directly.

## First-run setup

You need **two tokens** before Meeting Recorder can process recordings:

### 1. Anthropic API key — powers AI extraction

Used for summaries, action items, requirements, decisions, and prep briefs. Costs money, usually a cent or less per meeting on the default model, Haiku 5.5. You can also use another provider, or a free local model, under Settings → Setup → AI Models.

1. Sign up at [console.anthropic.com](https://console.anthropic.com)
2. **Billing → Buy credits** — add $5–10 to start
3. [**Settings → API Keys**](https://console.anthropic.com/settings/keys) → **Create Key**
4. **Permissions:** default (read/write is fine)
5. Copy the value (starts with `sk-ant-api03-`)

### 2. HuggingFace token — powers speaker identification

Used to download the pyannote diarization models (runs locally on your machine after download). Free.

1. Sign up at [huggingface.co/join](https://huggingface.co/join)
2. [**Settings → Access Tokens**](https://huggingface.co/settings/tokens) → **Create new token**
3. **Token type:** `Read` (Write and Fine-grained are unnecessary)
4. Copy the value (starts with `hf_`)
5. **Critical — accept model terms on BOTH of these pages** (otherwise speaker identification 403s on first Process):
   - <https://huggingface.co/pyannote/speaker-diarization-3.1> → click "Agree and access repository"
   - <https://huggingface.co/pyannote/segmentation-3.0> → click "Agree and access repository"

### Plug them in

1. Launch Meeting Recorder, go to **Settings** in the sidebar
2. Paste both tokens into the respective fields
3. Click **Save Settings**
4. **Restart the app** so the backend reloads config and downloads the pyannote models (~200 MB, one-time, happens on first Process)

Your keys and settings are kept in one file that only your account can read, with a copy of the keys in the OS keychain:

- Windows: `%LOCALAPPDATA%\MeetingRecorder\config.env`
- macOS: `~/Library/Application Support/MeetingRecorder/config.env`

## Dev loop (hot reload)

```powershell
npm run tauri dev
```

Starts Next.js dev server + launches Tauri window with hot reload. Python backend starts automatically. First-time Rust compile: 3-5 minutes. Subsequent runs: seconds.

The backend runs at `http://127.0.0.1:17645`, or at another free port if that one is taken. Every request but `/health` needs the token from the `extension-token` file next to `config.env`. On a Mac:

```sh
curl -H "Authorization: Bearer $(cat ~/Library/Application\ Support/MeetingRecorder/extension-token)" http://127.0.0.1:17645/sessions
```

To browse the FastAPI docs at `/docs`, start the backend by itself without a token check: `MEETING_RECORDER_AUTH_DISABLED=1 python server.py` from `backend/`. Never do that on a computer that records real meetings.

## Audio setup (loopback capture)

To capture other participants (not just your own voice):

### Windows

Nothing to install: Windows can record what any speaker or headset plays.
In the **Record** view, set **System Audio** to the device you listen on.

### macOS

- **macOS 13 or later:** in the **Record** view, set **System Audio** to
  **System audio — all apps (no BlackHole needed)**. Allow **Screen &
  System Audio Recording** when macOS asks, then stop and restart the
  recording.
- **macOS 12:** install the BlackHole driver and route your output through
  it — see [MAC_SETUP.md → Audio routing](./MAC_SETUP.md#audio-routing-for-system-audio-capture).

## Troubleshooting

| Issue | Fix |
|---|---|
| Only my voice was recorded | Windows: set System Audio to the device you listen on. Mac: choose "System audio — all apps" and allow Screen & System Audio Recording in System Settings → Privacy & Security, then restart the recording. |
| Calendar shows no meetings | Windows: needs Classic Outlook, or the Chrome extension. Mac: allow Calendars in System Settings → Privacy & Security. |
| Models failed to load | Invalid HuggingFace token, or you haven't accepted pyannote model terms. |
| App won't start | See `bootstrap.log` and `backend.log` in the app's data folder (`%LOCALAPPDATA%\MeetingRecorder`, or `~/Library/Application Support/MeetingRecorder`). Most often Python 3.12 is not installed. To rebuild the backend, quit the app, delete the `.venv` folder there, and start it again. |
| Built from source, and the backend won't start | Check that `backend/.venv` exists. Run `setup.py` again if not. |
| Help → Usage Guide inside the app | Full walkthrough of every feature |

## Project structure

```
meeting-recorder-v2/
├── src/                              # Next.js frontend
│   ├── app/                          # App router (page, layout, global CSS)
│   ├── components/
│   │   ├── record-view.tsx           # Start a recording, and follow it
│   │   ├── record/                   # Its parts: form, devices, calendar, transcript, Co-Pilot
│   │   ├── sessions-view.tsx         # Session history + bulk process
│   │   ├── follow-ups-view.tsx       # Action items aggregator
│   │   ├── decisions-view.tsx        # Decision log
│   │   ├── commitments-view.tsx      # Who promised what
│   │   ├── engagement-view.tsx       # Per-client register + Excel export
│   │   ├── knowledge-view.tsx        # Search + on-demand cited answers (one tab)
│   │   ├── clients-view.tsx          # Per-client dashboard
│   │   ├── prep-brief-view.tsx       # Meeting prep brief generator
│   │   ├── settings-view.tsx         # Settings: the tabs and the save button
│   │   ├── settings/                 # A file per card: AI Context Hub, templates, known speakers…
│   │   ├── usage-guide-view.tsx      # In-app help
│   │   ├── calendar-monitor.tsx      # Background meeting notifications
│   │   ├── onboarding-tour.tsx       # What to set up first
│   │   ├── shell/                    # Top bar, menu, messages, side panel
│   │   ├── common/                   # Parts that more than one page uses
│   │   └── record/, meeting/, …      # A folder per page, for its larger parts
│   └── lib/
│       ├── api.ts                    # FastAPI client
│       ├── guide.ts, tour.ts         # The text of the guide and the tour
│       └── nav.ts                    # The pages and their names
├── src-tauri/                        # Rust shell
│   ├── src/lib.rs                    # Spawns Python sidecar on startup
│   ├── tauri.conf.json               # App metadata + bundler config
│   └── icons/
├── backend/                          # Python FastAPI sidecar
│   ├── server.py                     # App setup, startup and shared helpers
│   ├── routers/                      # HTTP endpoints, one file per area
│   ├── config/
│   │   ├── settings.py               # User-visible settings (env-backed)
│   │   └── secrets.py                # Keychain copy of the API keys
│   ├── core/
│   │   ├── audio_capture.py          # Mic + WASAPI/BlackHole loopback
│   │   ├── mac_system_audio.py       # System audio on macOS 13+
│   │   ├── transcription.py          # Whisper (post-stop canonical)
│   │   ├── live_transcriber.py       # Whisper on speech chunks during record
│   │   ├── diarization.py            # Pyannote
│   │   ├── speaker_embeddings.py     # Cross-session fingerprint matching
│   │   ├── embeddings.py             # Sentence-transformers (semantic search)
│   │   └── summarizer.py             # Anthropic + OpenAI-compat router
│   ├── models/                       # Session, Segment, Speaker, SpeakerProfile
│   ├── services/
│   │   ├── recording_service.py      # Recording orchestration
│   │   ├── session_service.py        # Session CRUD
│   │   ├── speaker_profile_service.py# Known Speakers persistence
│   │   ├── search_service.py         # Semantic-index lookup
│   │   ├── qa_service.py             # Cross-meeting Q&A retrieval + LLM
│   │   ├── calendar_service.py       # Outlook COM (Win) / EventKit (Mac)
│   │   ├── follow_up_email.py        # Outlook (Win) / Mail.app (Mac)
│   │   ├── follow_up_owners.py       # Who a follow-up is addressed to
│   │   ├── hub_push_service.py       # AI Context Hub: send and read back
│   │   ├── export_worker.py          # Background copies and hub sends
│   │   ├── retention_service.py
│   │   └── export_service.py
│   ├── utils/
│   └── .env                          # Dev fallback (gitignored)
├── mcp-server/                       # Read-only MCP server for AI assistants
├── chrome-extension/                 # Reads the calendar from Outlook on the web
├── mobile/                           # Android companion app
├── docs/                             # Guides and release notes
├── scripts/                          # Build, signing and CI scripts
├── setup.py                          # One-command backend install
├── make_shortcut.py                  # Desktop shortcut creator
└── README.md
```

## License

[MIT](LICENSE).
