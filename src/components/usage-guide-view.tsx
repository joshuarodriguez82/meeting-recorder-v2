"use client";

import { useState } from "react";
import { Card, CardContent } from "@/components/ui/card";

type Section = { id: string; title: string; content: React.ReactNode };

// The example daily-briefing prompt the user pastes into M365 Copilot.
// Module constant (declared before SECTIONS, which references it) so the
// PromptBlock copy button hands over the exact text verbatim.
const BRIEFING_PROMPT = `☀️ DAILY MORNING BRIEFING
Act as my chief of staff. Prepare a briefing I can read in 5 minutes that tells me what I'd otherwise miss. Be direct, skip filler, and surface tensions or risks I should know about.

📬 INBOX — since my last sign-off
Review emails received since yesterday evening. For each item, decide: does this need me, today?

Needs my response today: list sender, subject, the specific ask (quote the sentence), suggested response angle, and deadline if stated.
Decisions awaiting me: anything where someone is blocked on my input. Name what they need and by when.
FYI but important: changes in scope, status, or stakeholder sentiment on projects I own — even if no action is requested.
Threads that escalated overnight: conversations where tone shifted, new people were added, or leadership was looped in.
Skip newsletters, calendar invites, automated alerts, and anything I'm only CC'd on unless it changes a project I lead.

📅 TODAY'S AGENDA
For each accepted meeting on my calendar today, in chronological order:

Meeting + time + attendees (flag if anyone senior or external is new to the recurring meeting).
Why this meeting exists: the actual decision or outcome it's meant to produce — not the agenda title.
My role: am I driving, contributing, or listening? If unclear from prior threads, say so.
Pre-read: the 1–2 most relevant recent docs, emails, or chat threads I should review beforehand.
What's changed since we last met (for recurring meetings): new commitments, blockers, or status shifts I should walk in knowing.
Open questions or risks I should raise.

Also flag: any back-to-back stretches with no prep buffer, and any meeting where I haven't responded to a pre-read request.

🎯 TOP PRIORITY TODAY
Based on deadlines, stakeholder pressure, and what's blocking others, what is the single most important thing I should move forward today? Justify it in 2–3 sentences referencing specific signals from my inbox or calendar — not generic productivity advice. If there's a credible second candidate, name it and explain the tradeoff.`;

const SECTIONS: Section[] = [
  {
    id: "getting-started",
    title: "Getting Started",
    content: (
      <>
        <p>
          Meeting Recorder captures meetings, transcribes them with Whisper (on your machine),
          identifies speakers with Pyannote (on your machine), and sends the transcript to an
          LLM (Claude by default, but also OpenRouter / Ollama / any OpenAI-compatible endpoint)
          to extract summaries, action items, requirements, and decisions. All audio and
          transcripts stay local — only the LLM call leaves your machine, and with Ollama even
          that stays local.
        </p>

        <p className="font-medium mt-4">First-run setup:</p>

        <div className="rounded-md border bg-muted/40 p-4 space-y-3 text-sm">
          <div>
            <div className="font-medium">1. HuggingFace Token (required — powers speaker identification)</div>
            <ol className="list-decimal pl-5 mt-1 space-y-0.5 text-muted-foreground">
              <li>Sign up at <a href="https://huggingface.co/join" target="_blank" rel="noreferrer" className="text-primary hover:underline">huggingface.co/join</a> (free)</li>
              <li><a href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer" className="text-primary hover:underline">Settings → Access Tokens</a> → Create new token → Type: <strong>Read</strong></li>
              <li>Copy the <code className="text-[11px]">hf_...</code> value</li>
              <li>
                <strong className="text-foreground">Critical:</strong> accept model terms on both pyannote pages, otherwise speaker diarization will 403:
                <ul className="list-disc pl-5 mt-0.5">
                  <li><a href="https://huggingface.co/pyannote/speaker-diarization-3.1" target="_blank" rel="noreferrer" className="text-primary hover:underline">pyannote/speaker-diarization-3.1</a></li>
                  <li><a href="https://huggingface.co/pyannote/segmentation-3.0" target="_blank" rel="noreferrer" className="text-primary hover:underline">pyannote/segmentation-3.0</a></li>
                </ul>
              </li>
            </ol>
          </div>
          <div>
            <div className="font-medium">2. Pick an AI Provider (for summaries + extractions)</div>
            <p className="text-muted-foreground pl-5 mb-2">
              In Settings you&apos;ll see a provider dropdown. Pick one and fill in just the fields it
              shows — the others disappear.
            </p>
            <ul className="list-disc pl-5 space-y-1 text-muted-foreground">
              <li><strong>Anthropic</strong> (paid) — best quality. Get a key at{" "}
                <a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noreferrer" className="text-primary hover:underline">console.anthropic.com</a> +
                add ~$5-10 credit. Paste into &quot;Anthropic API Key&quot;.</li>
              <li><strong>OpenRouter</strong> (free tier!) — Llama 3.3 70B, Gemini 2.0 Flash,
                Qwen 2.5 72B, DeepSeek R1, and more, all free (rate-limited to ~50 requests/day).
                Get a key at{" "}
                <a href="https://openrouter.ai/settings/keys" target="_blank" rel="noreferrer" className="text-primary hover:underline">openrouter.ai/settings/keys</a>.</li>
              <li><strong>Ollama</strong> (local, free, offline) — install{" "}
                <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className="text-primary hover:underline">ollama.com</a>,
                run <code className="text-[11px]">ollama pull llama3.1</code> (or any model), pick
                Ollama in the dropdown. No API key needed, nothing leaves your machine.</li>
              <li><strong>Custom OpenAI-compatible</strong> — any LM Studio / vLLM / Groq /
                Together / LocalAI / self-hosted endpoint.</li>
            </ul>
          </div>
          <div>
            <div className="font-medium">3. Click Save</div>
            <p className="text-muted-foreground pl-5">
              Restart the app so the backend picks up the new provider + key and downloads the
              pyannote models into cache (~200 MB, one-time, on first Process).
            </p>
          </div>
        </div>

        <p className="mt-4 font-medium">Then:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>Select your microphone and a loopback device for System Audio (Record tab)</li>
          <li>Pick a Whisper model (see &quot;Whisper Models&quot; section below)</li>
          <li>(Optional) Email recipient, auto-process toggles, retention policy</li>
          <li>(Optional, Windows) Settings → Recording &amp; Co-Pilot → Transcription Acceleration → enable GPU if you have an NVIDIA / AMD / Intel GPU (3-10× faster transcription)</li>
        </ul>

        <Tip>
          On Windows, the calendar and email drafts need <strong>Classic Outlook</strong>: New
          Outlook blocks COM automation. Without it, use the Chrome extension, which reads the
          calendar from Outlook on the web. A Mac uses Calendar.app and Mail or Outlook.
        </Tip>
        <Tip>
          API keys (HuggingFace, Anthropic, OpenRouter) and settings are kept in one file that
          only your account on this computer can read, with a copy of the keys in Windows
          Credential Manager or the macOS Keychain. The file is{" "}
          <code>%LOCALAPPDATA%\MeetingRecorder\config.env</code>{" "}
          (Win) or{" "}
          <code>~/Library/Application Support/MeetingRecorder/config.env</code>{" "}
          (Mac). It is plain text, so don&apos;t share it.
        </Tip>
      </>
    ),
  },
  {
    id: "today",
    title: "Today (daily briefing)",
    content: (
      <>
        <p>
          The <strong>Today</strong> tab is your morning dashboard — top priority, today&apos;s
          agenda, action items needing a response, FYI items, and checkbox-driven follow-ups
          you can tick off as you handle them. It&apos;s populated by the
          <strong> Meeting Recorder Chrome extension</strong>, which pulls four feeds from
          Microsoft 365 — Outlook day calendar, Outlook focused inbox, Teams Activity,
          Teams Chat — using your real signed-in Chrome session, and POSTs them here to be
          summarized by Claude into the structured view.
        </p>
        <Tip>
          <strong>Off by default — turn it on in Settings.</strong> To enable:
          <strong> Settings → Today / Daily Briefing tab</strong>. Once on, a Today tab appears
          at the top of the sidebar and becomes the default landing view. The toggle persists
          across restarts.
        </Tip>
        <p className="mt-2">
          The extension runs in YOUR Chrome, not a headless browser, so Microsoft&apos;s
          enterprise-tenant automation detection doesn&apos;t fire — the scrape authenticates
          with the same cookies you already use to read mail. This is the v2.16+ replacement
          for the Playwright-based in-app sync from earlier versions.
        </p>

        <h4 className="mt-5 mb-1 font-semibold">Step 1 — install the Chrome extension (one-time)</h4>
        <ol className="list-decimal pl-5 mt-2 space-y-1">
          <li>Download <code>chrome-extension.zip</code> from the Meeting Recorder release page
            on GitHub (it&apos;s an asset on every v2.16+ release).</li>
          <li>Extract the zip to a folder you&apos;ll keep around — Chrome reloads the extension
            from this folder on every browser start, so don&apos;t delete it.</li>
          <li>Open <code>chrome://extensions</code> in Chrome and flip on
            <strong> Developer mode</strong> (top-right toggle).</li>
          <li>Click <strong>Load unpacked</strong> and pick the extracted folder. The
            extension shows up as <em>Meeting Recorder — Capture OWA + Teams</em>.</li>
          <li>Pin its icon to the Chrome toolbar so it&apos;s easy to find.</li>
        </ol>

        <h4 className="mt-5 mb-1 font-semibold">Step 2 — paste the backend URL + token (one-time)</h4>
        <p>
          The extension talks to the recorder over HTTP on <code>127.0.0.1</code>. Both
          values are on the recorder&apos;s <strong>Settings → Chrome Extension</strong> card
          with one-click <em>Copy</em> buttons:
        </p>
        <ol className="list-decimal pl-5 mt-2 space-y-1">
          <li>Click the extension icon → <strong>Settings</strong> (the gear).</li>
          <li>Paste the <strong>Backend URL</strong> from the recorder
            (e.g. <code>http://127.0.0.1:17645</code>).</li>
          <li>Paste the <strong>Auth token</strong> — same card in the recorder, click
            <em> Show</em> then <em>Copy</em>.</li>
          <li>Click <strong>Save</strong>.</li>
        </ol>
        <Tip>
          <strong>Port stays at 17645 across recorder restarts</strong> in v2.16+, and the
          token is persisted at <code>%LOCALAPPDATA%\MeetingRecorder\extension-token</code>
          (Windows) / <code>~/Library/Application Support/MeetingRecorder/extension-token</code>{" "}
          (Mac). You only re-paste if you delete the token file to rotate, or if another app
          is squatting on port 17645 and the recorder falls back to a random port.
        </Tip>

        <h4 className="mt-5 mb-1 font-semibold">Step 3 — capture a briefing</h4>
        <p>
          <strong>Manual:</strong> click the extension icon → <strong>Capture &amp; Send</strong>.
          Chrome opens four background tabs (Outlook calendar / Teams Activity / Outlook
          inbox / Teams Chat), waits for each to render, extracts the text, closes them, and
          POSTs the whole payload to the recorder. The Today tab fills in within a few
          seconds. Total wall-clock is usually 30–90s depending on how cold Teams is.
        </p>
        <p className="mt-2">
          <strong>Scheduled (recommended):</strong> in the extension popup, flip on
          <strong> Auto-capture</strong> and pick up to three local times of day (defaults are
          <code> 08:00</code>, <code>12:00</code>, <code>17:00</code>). The background service
          worker fires a Chrome alarm at each time, runs the same capture, and updates Today
          automatically. The alarms re-arm on browser start, persist across Chrome restarts,
          and dedupe (no two captures within an hour). Chrome doesn&apos;t need to be focused
          or even have a window open — as long as Chrome is running, the alarms fire.
        </p>

        <Tip>
          The <strong>Right Now</strong> tile on the Today page reflects the current recording
          state — when you&apos;re mid-meeting, it shows the live recording and a link to the
          Record view; when you&apos;re idle, it shows the next agenda item from the briefing.
        </Tip>
        <Tip>
          <strong>Check off action items.</strong> Items under <em>Needs your response</em>{" "}
          have checkboxes. Tick them as you handle each one — the state survives the next
          capture, so the 12:00 PM refresh won&apos;t un-check what you cleared at 09:00 AM.
        </Tip>
        <Tip>
          <strong>Right-click → Manage extensions → Service worker → Inspect</strong> opens
          the extension&apos;s console. If a capture comes up short on one source, the worker
          logs <code>[ext] Teams Activity: N chars, exit=…, landed_url=…</code> per source —
          enough to tell whether a tab bounced to a login page or just had nothing to show.
        </Tip>

        <h4 className="mt-5 mb-1 font-semibold">Fallback — manual Copilot paste</h4>
        <p>
          If you can&apos;t install the Chrome extension (locked-down work machine, no Chrome,
          etc.) the older Microsoft 365 Copilot scheduled-prompt workflow is still wired up.
          Run this prompt in M365 Copilot, copy the output, and click <strong>Import
          briefing</strong> on the Today tab to paste it in. Same parser, same structured
          view.
        </p>
        <PromptBlock text={BRIEFING_PROMPT} />
      </>
    ),
  },
  {
    id: "recording",
    title: "Recording",
    content: (
      <>
        <ol className="list-decimal pl-5 space-y-2">
          <li>Pick a meeting from <strong>Upcoming Meetings</strong> (shows the next 7 days from
            your Classic Outlook calendar) or type a name manually.</li>
          <li>Tag with Client, then Project. <strong>Project autocomplete is scoped to the
            selected client</strong> — you&apos;ll only see projects that were previously tagged
            under that client, so you can&apos;t accidentally cross-tag. Changing the Client clears
            the Project field.</li>
          <li>Pick a Template (see <strong>Summary Templates</strong> section — defaults include
            eighteen built-ins across pre-sales, delivery and account management, plus any
            custom templates you&apos;ve added — see the Summary Templates section).</li>
          <li>Select your mic + System Audio loopback device.</li>
          <li>Click <strong>Start Recording</strong> (bottom of the Audio Devices card).</li>
          <li>When done, <strong>Stop</strong>. A &quot;Just Recorded&quot; card appears with an <strong>Open Session</strong> button.</li>
        </ol>
        <Tip>
          <strong>Calendar list survives nav switches.</strong> Clicking between Record / Sessions /
          Clients won&apos;t drop the loaded meetings. Silent auto-refresh kicks in when the window
          regains focus — useful if you just accepted a meeting in Outlook.
        </Tip>
        <Tip>
          <strong>Client auto-tagging from attendees.</strong> Clicking <strong>Use</strong> on a
          calendar meeting will pre-fill the Client field when the meeting&apos;s attendee email
          domains match an existing client you&apos;ve tagged before. It learns from your own
          history — no configuration. First time you tag meetings with <code>@acme.com</code>
          attendees to &quot;Acme,&quot; the next one auto-fills. Ties or new domains → leaves Client
          blank, you pick manually like today.
        </Tip>
        <Tip>
          <strong>Audio device selection is persistent.</strong> Your mic + loopback choices are
          saved by device name (not index) so they survive reboots, USB re-plugs, and index
          shuffling across audio APIs.
        </Tip>
        <Tip>
          <strong>Automatic host-API fallback.</strong> If your selected mic refuses to open under
          WASAPI (common with webcams like Insta360 when another app is using them), the backend
          silently retries the same physical device under MME → DirectSound → WDM-KS before giving
          up. The error toast only appears if every host API fails.
        </Tip>
        <Warn>
          If System Audio is &quot;Skip&quot;, only your voice is captured — not the other participants.
          On Windows, choose the speakers or headset you listen on. On macOS 13 or later, choose{" "}
          <strong>System audio — all apps</strong> and allow Screen &amp; System Audio Recording
          when macOS asks; then stop and restart the recording.
        </Warn>
        <Warn>
          <strong>Match the audio formats on long recordings (Windows).</strong>
          Open <code>mmsys.cpl</code> (or click <em>Open Sound Control Panel</em>
          in the Record view banner when the app flags a mismatch). On the
          Recording tab, right-click your mic → Properties → Advanced → set
          <em>Default Format</em>. On the Playback tab, do the same for your
          speakers. <strong>Both devices must use the same sample rate AND bit
          depth</strong> (e.g. both <em>2 channel, 16 bit, 48000 Hz</em>). When
          they differ — say a 16-bit mic and a 24-bit speaker — the Windows
          audio engine resamples each side independently, and the mic and
          system-audio tracks drift apart over the course of a long recording
          (~30 s on a 50-min meeting, enough to mis-attribute speakers near
          the end). v2.10.6 detects this automatically and warns above the
          device pickers, but the underlying setting lives in Sound Control
          Panel — fix it once per device and it sticks.
        </Warn>
        <Tip>
          <strong>Auto-record from calendar</strong> (toggle in the Upcoming Meetings card
          header). When on, the app watches your calendar and starts a recording automatically
          at each meeting&apos;s scheduled start time, with the meeting name, attendees, and
          scheduled end already wired up — so the auto-stop watchdog catches overrun + silence
          for free. Filters out all-day events and only fires for events that include a
          Teams / Zoom / Meet / Webex / GoToMeeting / BlueJeans / Whereby link. Manual
          recordings always win: while you&apos;re already recording (manually or auto), no new
          auto-start fires, and a calendar meeting that opens during a manual recording is
          marked handled so it won&apos;t pounce the moment you hit Stop. The toggle state
          persists across restarts.
        </Tip>
        <Tip>
          <strong>Screenshots during a recording.</strong> While recording,
          a <strong>Screenshot</strong> button sits next to Stop. Click it
          to capture your screen — on a multi-monitor setup a small
          chooser asks which display. Each shot is saved with the meeting
          and, on processing, sent to Claude as visual context so the
          summary can reference what was on screen (diagrams, dashboards,
          slides). Review them anytime on the session&apos;s new
          <strong>Screenshots</strong> tab. macOS asks for Screen
          Recording permission the first time.
        </Tip>
        <Tip>
          <strong>Click a calendar meeting to expand it.</strong> The
          chevron on each Upcoming Meeting opens its attendees, the
          invite&apos;s agenda/body, and a one-click <strong>Join
          meeting</strong> button (the join link is auto-detected from the
          invite). The agenda is also fed into the AI <strong>Brief</strong>
          so it&apos;s tailored to what that specific meeting is about.
          Details load on demand to keep the list fast.
        </Tip>
        <Tip>
          <strong>Auto pre-meeting briefs.</strong> Turn on
          <strong> Settings → Auto pre-meeting brief</strong> and the app
          will generate a prep brief from your prior sessions a few minutes
          before each calendar meeting (configurable lead time) and fire a
          notification when it&apos;s ready. Runs on a backend timer, so it
          works even if the app isn&apos;t focused. Off by default — it
          costs one LLM call per meeting.
        </Tip>
        <Tip>
          <strong>Add context to a Brief.</strong> The Brief modal on
          each upcoming meeting now has a context box at the top —
          drop in things the invite & meeting history can&apos;t see
          (exec asks, procurement redlines, recent email thread, a
          customer mood shift) and hit <strong>Regenerate with
          context</strong>. The first brief auto-generates with no
          context on open so the modal stays one-click for the common
          case; the box is there if you need to sharpen the output.
          Same pattern as the Prep Brief tab&apos;s context input.
        </Tip>
        <Tip>
          <strong>Never auto-record a meeting.</strong> Each calendar tile
          has a <strong>No auto</strong> toggle. Flag a meeting (e.g. a
          recurring 1:1) and it&apos;s permanently skipped by auto-record,
          including every future occurrence. Survives restarts.
        </Tip>
        <Tip>
          <strong>Conference room mode</strong> (toggle below the device selectors): turns off
          system-audio loopback entirely and captures only the mic. Use it when you&apos;re in a
          physical conference room with the laptop on the table, the remote party is on
          speakers, and your mic is picking everyone up acoustically. Avoids the double-capture
          (mic + loopback both recording the same far-end audio) that produces a 1–2s echo on
          playback in that setup. Live transcript labels segments as <strong>Room</strong>
          rather than <strong>You</strong>, and the post-stop pyannote pass diarizes everyone
          into proper SPEAKER_00 / SPEAKER_01 / … labels you can rename afterwards. The toggle
          persists across sessions in localStorage.
        </Tip>
      </>
    ),
  },
  {
    id: "session-detail",
    title: "Session Detail",
    content: (
      <>
        <p>
          Clicking any session anywhere in the app (Sessions list, Follow-Ups, Decisions,
          Knowledge Base, Clients) opens its <strong>Session Detail</strong> dialog with tabs:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Overview</strong> — audio player (scrub/replay), edit meeting name, template, client, project tags, and run any AI extraction.</li>
          <li><strong>Transcript</strong> — full speaker-labeled timestamped transcript.</li>
          <li><strong>Speakers</strong> — who was detected, how many segments each spoke. <strong>Click any speaker name to rename them</strong> — the new label flows into the transcript and all future AI outputs. Speakers who introduce themselves (&quot;Hi, I&apos;m Sarah&quot;) or are called on by name are now auto-named and their voiceprint saved automatically, so they&apos;re recognized in future meetings with no manual labeling.</li>
          <li><strong>Screenshots</strong> — any screenshots you captured during the meeting; click a thumbnail to enlarge. These are also sent to Claude as visual context for the summary.</li>
          <li><strong>Summary</strong> — AI summary tailored to the template.</li>
          <li><strong>Actions</strong> — extracted action items (owner + task + due date).</li>
          <li><strong>Decisions</strong> — ADR-style decision log.</li>
          <li><strong>Requirements</strong> — FR/NFR tables.</li>
        </ul>
        <Tip>
          <strong>Auto-process is on by default.</strong> When a recording
          stops the full pipeline (transcribe → speakers → summary →
          actions → decisions → requirements → commitments) runs
          automatically — no need to open each session and click Process.
          This now fires no matter HOW the recording stopped: the Record
          view Stop button, the sidebar recording-pill Stop, or an
          automatic stop (silence / overrun / hard cap on an auto-recorded
          meeting). Processing runs in the background; the session fills in
          its AI tabs on its own when it finishes. Toggle it under
          Settings → &quot;Auto-process after recording stops&quot; if
          you&apos;d rather do it manually.
        </Tip>
        <Tip>
          Tabs are disabled if their content hasn&apos;t been generated yet. Go to the Overview tab and
          click the matching AI Action button to generate it.
        </Tip>
        <Tip>
          <strong>Playback:</strong> the Overview tab shows an inline audio player so you can scrub
          through the recording — useful for verifying who said what, or spotting details the
          transcript missed.
        </Tip>
      </>
    ),
  },
  {
    id: "ai-actions",
    title: "AI Extractions",
    content: (
      <>
        <p>
          In the Session Detail <strong>Overview</strong> tab:
        </p>
        <div className="grid grid-cols-1 gap-3 mt-3">
          <BtnDesc emoji="⚙" name="Process" desc="Transcribes audio with Whisper + identifies speakers with Pyannote." />
          <BtnDesc emoji="✨" name="Summarize" desc="Template-aware summary via Claude." />
          <BtnDesc emoji="📋" name="Action Items" desc="Owner, task, due date, decisions, open questions." />
          <BtnDesc emoji="🎯" name="Decisions" desc="ADR log: Decided, Rationale, Alternatives, Owner, Impact." />
          <BtnDesc emoji="📝" name="Requirements" desc="FR/NFR tables with priority and owner." />
        </div>
        <Tip>
          Status icons in session rows (🎤 ⚙ ✨ 📋 🎯 📝) show at a glance what&apos;s been extracted.
          Hover any icon for a tooltip.
        </Tip>
      </>
    ),
  },
  {
    id: "notes",
    title: "Session Notes",
    content: (
      <>
        <p>
          Every session has a <strong>Notes</strong> tab (next to Overview in the session dialog).
          Use it for everything the transcript can&apos;t capture on its own:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>Off-call context — what was said in the hallway after the call ended, what someone
            told you in a private chat, decisions that happened over email.</li>
          <li>Reminders to yourself — &quot;call Hooli Friday about pricing&quot;, &quot;don&apos;t forget
            the SOW needs legal review before sending.&quot;</li>
          <li>Your own follow-ups — commitments you made that weren&apos;t verbalized on-mic.</li>
          <li>Corrections — if the transcript mis-heard a proper noun or decision, note the truth
            and Claude will weight it over the transcript.</li>
        </ul>
        <p className="mt-3">
          Notes are fed into every AI extraction — summary, action items, decisions, requirements.
          Claude treats them as <strong>authoritative context</strong> since you know things the audio
          doesn&apos;t. Re-run any extraction after editing notes to pick up the update.
        </p>
        <Tip>
          You can edit notes <strong>before or after</strong> processing. If you edit after, hit
          <strong> Re-process</strong> (or just re-run the specific extraction) to regenerate with
          the new context.
        </Tip>
      </>
    ),
  },
  {
    id: "knowledge",
    title: "Knowledge Base",
    content: (
      <>
        <p>Every recording becomes part of a searchable knowledge base:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Sessions</strong> — full history, filter by name/client/project, bulk-process, click any row to open. Hover a row to see a pencil icon for inline rename. Top-right has two utilities: <strong>Open Recordings Folder</strong> (jumps to <code>%LOCALAPPDATA%\MeetingRecorder\recordings</code> in Explorer) and <strong>Import Recording</strong> (for a meeting recorded somewhere else — a Teams or Zoom video such as <code>.mp4</code> / <code>.mov</code>, or an audio file. Click it or drop the file anywhere on the Sessions tab, name and tag it, and it is transcribed and summarized like any other session. A video&apos;s sound track is extracted locally; the video itself isn&apos;t copied).</li>
          <li><strong>Follow-Ups</strong> — action items grouped by (meeting, owner). Five tasks for one person from one meeting = one expandable card. Click the external-link icon to jump to the source session&apos;s Actions tab. Each item has a <strong>checkbox</strong> to mark it done — state persists in a per-session sidecar so it survives re-processing.</li>
          <li><strong>Commitments</strong> — see the dedicated <strong>&quot;Tracking Commitments, Follow-Ups &amp; Decisions&quot;</strong> section below. Cross-meeting tracker for things people promised, with status, due dates, and overdue alerts.</li>
          <li><strong>Decisions</strong> — ADR log, click a decision to see full context. &quot;Open Meeting →&quot; to jump in. Status can be set to <strong>active</strong> (default), <strong>implemented</strong>, or <strong>superseded</strong> directly from the row — the state shows in the badge alongside.</li>
          <li><strong>Knowledge Base</strong> — one box for both halves of retrieval, replacing the old separate Search and Ask tabs. Type and results appear as you go, free and with no AI call: <strong>Keyword</strong> regex-matches titles, summaries and extractions (with an opt-in pass over transcript bodies), <strong>Semantic</strong> ranks chunks by meaning and also covers Knowledge Folder documents. Click a session result to open it; document results show their name, owning client and path. Press <strong>Answer</strong> (or ⌘/Ctrl+Enter) when you want Claude to read the same matches and write a cited answer instead — that&apos;s the only thing here that costs an AI call, and it never fires on its own. Follow-ups continue in the same thread, and the client/project scope applies to search and answer alike.</li>
          <li><strong>Clients</strong> — create clients, nest projects inside each one, tag meetings manually or via <strong>AI Suggest</strong>. Each client has a dashboard with stats, meetings, and a chip row for drilling into individual projects.</li>
          <li><strong>Prep Brief</strong> — filter by client and (optionally) project. The project dropdown is scoped to the selected client, so you can never cross-contaminate contexts. Generates a pre-meeting brief with recent context, open items, risks, and suggested discussion points.</li>
        </ul>
      </>
    ),
  },
  {
    id: "tracking-items",
    title: "Tracking Commitments, Follow-Ups & Decisions",
    content: (
      <>
        <p>
          Three sidebar sections give you cross-meeting views over the items Claude extracts
          when you process a recording. They&apos;re related but distinct — pick the right
          tool for the job:
        </p>
        <div className="grid grid-cols-1 gap-3 mt-3">
          <div className="border rounded-md p-3 space-y-2">
            <p className="font-medium">Follow-Ups — &quot;what action items haven&apos;t I closed?&quot;</p>
            <p className="text-sm text-muted-foreground">
              Action items extracted from each session, grouped by (meeting, owner). Best for
              the personal-task view: open the section, scan what&apos;s on your plate, check
              boxes as you finish each item. State persists per item in a sidecar JSON
              (<code>session_&lt;id&gt;.item_status.json</code>) so it survives re-processing
              of the parent session — re-running Action Items won&apos;t un-check items
              you&apos;ve already marked done.
            </p>
            <p className="text-sm text-muted-foreground">
              <strong>Per-item state:</strong> done / not done (a single checkbox).
            </p>
          </div>
          <div className="border rounded-md p-3 space-y-2">
            <p className="font-medium">Commitments — &quot;who promised me what and is it overdue?&quot;</p>
            <p className="text-sm text-muted-foreground">
              A richer cross-meeting tracker for things people promised on-mic with the
              metadata you need to chase them: WHO promised (with inferred email), WHAT
              (paraphrased + verbatim quote), source session + timestamp, DUE date resolved
              from natural-language phrases (&quot;by Friday&quot;, &quot;end of next week&quot;), SIDE
              (internal vs customer), and a status state machine.
            </p>
            <p className="text-sm text-muted-foreground">
              <strong>Per-item state:</strong> active (default — includes awaiting + overdue),
              awaiting (in-flight, before due date), overdue (past due, still awaiting),
              delivered (you marked it done), dismissed (you decided it&apos;s no longer
              relevant). Filter the view by any of those plus &quot;all,&quot; and by side
              (what they owe me vs what I owe them).
            </p>
            <p className="text-sm text-muted-foreground">
              <strong>Updating:</strong> open the Commitments tab, find the row, click the
              status badge to flip it. Optimistic UI — the change is reflected immediately
              and saved to the sidecar JSON (<code>session_&lt;id&gt;.commitments.json</code>)
              in the background.
            </p>
            <p className="text-sm text-muted-foreground italic">
              Commitments are a <em>superset</em> of action items. Claude re-runs a richer
              extraction over the raw transcript when you process a session, because the
              standard Action Items extraction throws away the verbatim quote and inferred
              due date that the tracker uniquely needs.
            </p>
          </div>
          <div className="border rounded-md p-3 space-y-2">
            <p className="font-medium">Decisions — &quot;what did we agree to, and is it still the plan?&quot;</p>
            <p className="text-sm text-muted-foreground">
              ADR-style decision log. Each entry has Decided / Rationale / Alternatives /
              Owner / Impact, extracted by Claude during processing. Cross-meeting view in
              the sidebar; per-session view in the Decisions tab of the session dialog.
            </p>
            <p className="text-sm text-muted-foreground">
              <strong>Per-item state:</strong> active (default), implemented, superseded.
              &quot;Superseded&quot; is the right call when a later decision overrules an earlier
              one — keeps the audit trail without cluttering &quot;current plan&quot; views.
            </p>
            <p className="text-sm text-muted-foreground">
              <strong>Updating:</strong> click the status badge on the row to cycle through
              the three options. Like commitments, stored in a per-session sidecar
              (<code>session_&lt;id&gt;.item_status.json</code>) so re-processing the session
              doesn&apos;t wipe your state.
            </p>
          </div>
        </div>
        <Tip>
          <strong>State survives sync.</strong> All three state sidecars
          (<code>*.item_status.json</code> and <code>*.commitments.json</code>) live in the
          recordings folder, so when you point the recordings folder at OneDrive / iCloud,
          your &quot;Mike still owes me the SOW&quot; tracking and your &quot;item X done&quot;
          checkboxes follow you across devices automatically. See Sync Across Devices.
        </Tip>
        <Tip>
          <strong>Status updates don&apos;t trigger re-processing.</strong> Marking a follow-up
          done or flipping a decision to &quot;superseded&quot; only updates the sidecar — it
          doesn&apos;t re-run Whisper / Claude. Cheap, instant, no Claude tokens burned.
        </Tip>
        <Warn>
          The state is keyed by a stable hash of the item&apos;s text. If you edit the
          underlying markdown that Claude wrote (in the session detail Actions / Decisions
          tab) and the text changes substantively, the hash changes and the &quot;done&quot;
          state for the old text won&apos;t map to the new one. Re-check the box after large
          edits.
        </Warn>
      </>
    ),
  },
  {
    id: "engagements",
    title: "Engagements (per-client register + Excel export)",
    content: (
      <>
        <p>
          The <strong>Engagements</strong> tab rolls every meeting for one client up
          into a single living register, and exports it to a hand-editable Excel
          workbook. Where Follow-Ups / Decisions are per-item cross-meeting views,
          this is the <em>engagement-level</em> picture: &quot;across every ACME
          call, what are all the requirements, decisions, action items, and open
          questions — deduped, with which meeting each came from?&quot;
        </p>
        <p className="font-medium mt-3">Using it:</p>
        <ol className="list-decimal pl-5 space-y-1">
          <li>Pick a <strong>client</strong> (and optionally a <strong>project</strong>) from the dropdowns.</li>
          <li>
            The register renders: Requirements / Decisions / Action Items / Open
            Questions, each item showing status, a &quot;from notes&quot; marker when it
            came from your session notes rather than the transcript, and provenance
            (how many meetings, last seen, which sessions).
          </li>
          <li>
            Click <strong>Export to Excel</strong> — a workbook is written to the
            client&apos;s export folder (or the recordings folder if none is set)
            and the path is shown in a toast.
          </li>
        </ol>
        <p className="text-sm text-muted-foreground mt-3">
          The workbook has an Overview sheet, one sheet per record type, and a
          <strong> Changes since last export</strong> sheet. It&apos;s designed to be
          hand-edited: every record sheet has two human-owned columns —
          <strong> Status</strong> and <strong>Notes</strong> — that are <em>never</em>
          overwritten. Re-export after the next meeting and it regenerates the same
          file in place, carrying your Status/Notes forward (matched by a durable
          record id, with a text fallback so a re-extraction can&apos;t orphan them).
          An item that&apos;s no longer detected isn&apos;t deleted — it stays, flagged
          &quot;carried over (last seen …)&quot;, with your edits intact.
        </p>
        <Tip>
          <strong>Structured records are created automatically</strong> when a session
          is processed (the same auto-process that produces the summary). The
          register reads those. Sessions recorded by an older build won&apos;t have
          them until reprocessed.
        </Tip>
        <Warn>
          If the workbook is open in Excel (or mid-OneDrive-sync) when you re-export,
          it will <strong>not</strong> overwrite it — it writes a dated
          &quot;(conflicted …)&quot; copy and warns you in the toast, so hand-entered
          Status/Notes are never destroyed. Close the file and re-export to merge.
        </Warn>
      </>
    ),
  },
  {
    id: "insights",
    title: "Insights",
    content: (
      <>
        <p>
          The <strong>Insights</strong> tab is a cross-meeting trend dashboard. Pick a date
          window (or leave it open) and optionally scope to one client; the page renders three
          aggregated views computed live over your session library:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Time allocation</strong> — total recorded time bucketed by client and by
            summary template, so you can see where your meeting hours are actually going.
          </li>
          <li>
            <strong>Recurring topics</strong> — common phrases extracted from summaries,
            grouped per client. Useful for noticing which threads keep coming back without
            being closed out.
          </li>
          <li>
            <strong>Open loops</strong> — follow-ups and decisions that are still unchecked
            past a staleness threshold (30 days by default). Pulled from the same
            per-item state you maintain in the Follow-Ups / Decisions tabs, so checking an
            item off there removes it here.
          </li>
        </ul>
        <Tip>
          Everything is computed on demand from the session JSONs you already have on disk —
          no separate index to build, no separate database to back up. Open Insights and the
          aggregation runs in under a second on a typical library.
        </Tip>
      </>
    ),
  },
  {
    id: "live-and-search",
    title: "Live Transcription, Search & Q&A",
    content: (
      <>
        <p className="font-medium">Live transcription panel (during recording)</p>
        <p>
          A rolling preview of what&apos;s being said appears next to the recording controls
          while audio is being captured. Each segment is tagged{" "}
          <strong>You</strong> (your mic) or <strong>Them</strong> (system audio — everyone
          else on the call). The two streams are transcribed independently rather than mixed,
          which keeps your voice from drowning out the far end. Text arrives a sentence or so
          at a time, 8 seconds at most, and can still contain mistakes, which is why the
          canonical post-stop transcript (run by <strong>Process</strong>) is what gets
          persisted. Disable in{" "}
          <strong>Settings → Workflow → Live transcription during recording</strong>{" "}
          on slower machines or when the live preview is just noise.
        </p>

        <p className="font-medium mt-4">In-call search (during recording)</p>
        <p>
          A second panel appears beside the live transcript while
          you&apos;re recording, with a toggle for two scopes:
        </p>
        <ul className="list-disc list-inside ml-2 mt-1">
          <li>
            <strong>This call</strong> (default) — instant text find
            through the live transcript above. Type a phrase, hit Find,
            and matching segments highlight with timestamps and the You
            / Them speaker tag. No AI call, no API cost, no latency.
            Best for &ldquo;did anyone mention X yet?&rdquo; or &ldquo;what
            was that company name?&rdquo;.
          </li>
          <li>
            <strong>This call (AI)</strong> — Claude answers a question
            grounded in the live transcript so far. Useful when the
            answer isn&apos;t a literal phrase someone said (&ldquo;what
            number did she mention for Q3?&rdquo;,
            &ldquo;summarize what we&apos;ve discussed about the timeline&rdquo;).
            Costs an API call. The most recent ~8 KB of transcript is
            sent as context — older callers get truncated to keep the
            prompt cheap.
          </li>
          <li>
            <strong>Past meetings</strong> — semantic search across your
            indexed history, answered by Claude with citations. Same
            pipeline as the standalone Q&amp;A tab. Click-through to
            source sessions is disabled during a recording so you
            don&apos;t navigate away mid-call — the cited session IDs are
            shown for follow-up afterward.
          </li>
        </ul>

        <p className="font-medium mt-4">Speaker bleed reduction (mic duck)</p>
        <p>
          If you record over speakers (vs. headphones), your mic picks
          up the far end&apos;s voice and pollutes the live &ldquo;You&rdquo;
          transcript with garbled echoes. The live pipeline now applies
          a duck gate — when system audio is loud, the mic stream
          feeding the live transcript is attenuated so the loopback
          channel (which already captures the far end cleanly) carries
          the signal. The mic recording on disk is untouched, so the
          canonical post-stop transcript still has full-fidelity audio
          for proper speaker diarization.
        </p>

        <p className="font-medium mt-4">Free AI providers</p>
        <p>
          Settings → AI Provider now includes presets for{" "}
          <strong>Groq</strong> (free, fastest hosted inference),{" "}
          <strong>Google Gemini</strong> (free tier), in addition to
          existing <strong>OpenRouter</strong> (free-tier Llama / Qwen /
          DeepSeek) and <strong>Ollama</strong> (fully local). Each
          preset auto-fills the base URL and a default model so you
          only need to paste the API key (Ollama doesn&apos;t even
          need that). Sign-up links are listed inline.
        </p>

        <p className="font-medium mt-4">Semantic search across meetings</p>
        <p>
          The <strong>Knowledge Base</strong> tab&apos;s Semantic mode does meaning-based retrieval,
          not just keyword match. Type <em>&quot;billing concerns from finance&quot;</em> and you get hits
          where someone said <em>&quot;the CFO is worried about invoice timing&quot;</em> — wording you
          never typed. Powered by a local 22 MB sentence-transformer (MiniLM-L6); no embeddings
          ever leave the machine. Filters by client / project apply on top of the semantic ranking.
        </p>

        <p className="font-medium mt-4">Cross-meeting Q&A with citations</p>
        <p>
          The <strong>Answer</strong> button in the Knowledge Base tab (this was its own
          <strong> Q&A</strong> tab until the two merged). Ask a natural-language question
          (&quot;what did we decide
          about the migration phasing?&quot;) and the answer streams back inline with citations
          like <code>[ABC123 @ 12:34]</code> — click the citation to jump to that moment in
          the source session. Each turn is independent (no multi-turn memory yet); scope by
          client or project to keep retrieval focused on one account.
        </p>

        <p className="font-medium mt-4">Cross-session speaker fingerprinting</p>
        <p>
          When you rename a speaker (e.g. SPEAKER_01 → &quot;Jane Roe&quot;), the embedding
          fingerprint is saved. Future sessions where Maria speaks will auto-label her — no
          re-tagging. Manage the roster in <strong>Settings → Known Speakers</strong>: rename,
          delete, or merge two profiles that ended up as separate entries (typical when the same
          person was labeled differently before enough samples accumulated). Profiles are stored
          locally in <code>speaker_profiles.json</code>; nothing leaves the machine.
        </p>
      </>
    ),
  },
  {
    id: "live-copilot",
    title: "Live Co-Pilot",
    content: (
      <>
        <p>
          While you&apos;re recording, the Co-Pilot reads the live transcript
          and keeps one running board of what&apos;s worth acting on, in three
          groups:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Questions to ask</strong> — gaps the conversation
            hasn&apos;t closed.
          </li>
          <li>
            <strong>Risks &amp; assumptions</strong> — things the room
            hasn&apos;t acknowledged.
          </li>
          <li>
            <strong>Follow-ups</strong> — concrete next steps.
          </li>
        </ul>
        <p>
          It runs in the background for the whole recording, whichever tab
          you&apos;re on, and knows the meeting from its calendar invite —
          name, client, project, organiser and attendees — and who is
          speaking. A suggestion it makes again is merged into the existing
          entry instead of piling up. For each item you can mark it{" "}
          <strong>done</strong> (asked or handled), <strong>save</strong>{" "}
          it as a follow-up, decision or note, or <strong>dismiss</strong>{" "}
          it; the Co-Pilot is told, so it stops raising it. Handled items
          collapse under <strong>Handled</strong>, with Undo.
        </p>
        <p>
          <strong>Ask</strong> answers a question about the call so far —
          &ldquo;what did they say about the timeline?&rdquo; — from the
          transcript, and says so when it hasn&apos;t come up. Everything is
          saved with the session; what you dismissed is left out of the
          meeting summary.
        </p>

        <p className="font-medium pt-2">Turning it on</p>
        <p>The co-pilot is opt-in — there are two ways to enable it:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Settings → Workflow → Live Co-Pilot</strong>.
            Persists across restarts.
          </li>
          <li>
            <strong>The Co-Pilot switch in the recording bar</strong> (next
            to Screenshot / Stop). Flip on or off mid-call without leaving
            the page; safe to toggle while recording.
          </li>
        </ul>
        <p>
          Requires <strong>Live transcription</strong> to also be on — the
          co-pilot reads from the same segment stream.
        </p>

        <p className="font-medium pt-2">Cost &amp; the optional cheap model</p>
        <p>
          By default each tick costs an LLM call on your main provider —
          about <strong>3 cents per hour</strong> of meeting on Claude Haiku
          5.5. The Co-Pilot card in Settings estimates it for your model. To drop the live side to $0 you can override just the
          co-pilot&apos;s model in{" "}
          <strong>Settings → Live Co-Pilot model</strong> (the card appears
          when the feature is on):
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Ollama</strong> (local, free): install from{" "}
            <a
              href="https://ollama.com/download"
              className="underline"
              target="_blank"
              rel="noreferrer"
            >
              ollama.com
            </a>
            , run <code>ollama pull llama3.1</code>, set base URL to{" "}
            <code>http://localhost:11434/v1</code>.
          </li>
          <li>
            <strong>OpenRouter free tier</strong>: free models with ~50
            requests/day cap (one long meeting can hit it).
          </li>
        </ul>
        <p>
          Post-meeting summaries stay on whatever your main AI Provider is —
          the override only affects the 45-second tick calls.
        </p>

        <p className="font-medium pt-2">Controls inside the panel</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Refresh now</strong> — force an immediate tick (e.g.
            after a key moment in the meeting).
          </li>
          <li>
            <strong>Pause</strong> — stop the 45-second timer (the panel
            stays visible; toggle back on to resume).
          </li>
        </ul>
      </>
    ),
  },
  {
    id: "ollama-setup",
    title: "Running Ollama locally (for $0 Live Co-Pilot ticks)",
    content: (
      <>
        <p>
          Ollama runs an LLM on your own machine, so the Live Co-Pilot&apos;s
          45-second tick calls cost <strong>nothing</strong>. The
          post-meeting summary stays on your main provider (Anthropic
          Haiku, recommended for vision + quality), only the live side
          moves to local inference.
        </p>

        <p className="font-medium pt-2">Install Ollama</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Windows / macOS:</strong> download the installer
            from{" "}
            <a
              href="https://ollama.com/download"
              target="_blank"
              rel="noreferrer"
              className="text-primary hover:underline"
            >
              ollama.com/download
            </a>{" "}
            and run it. Ollama installs as a background service and
            auto-starts at login — you should see a llama icon in the
            system tray (Windows) or menu bar (macOS).
          </li>
          <li>
            <strong>Verify it&apos;s running</strong> by visiting{" "}
            <code className="text-[11px]">http://localhost:11434</code>{" "}
            in your browser. You should see
            &ldquo;Ollama is running&rdquo;.
          </li>
        </ul>

        <p className="font-medium pt-2">Pull a model</p>
        <p>
          Open a terminal (PowerShell on Windows, Terminal on macOS) and
          run one of:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <code className="text-[11px]">ollama pull llama3.1</code> —
            ~5 GB, our default recommendation. Good JSON compliance,
            3–8&nbsp;s per tick on modern hardware.
          </li>
          <li>
            <code className="text-[11px]">ollama pull qwen2.5:7b</code>{" "}
            — slightly better at &ldquo;what&apos;s the unspoken
            assumption&rdquo; style prompts; similar size and speed.
          </li>
          <li>
            <code className="text-[11px]">ollama pull llama3.2:3b</code>{" "}
            — fallback for older machines. ~2 GB, 1–3&nbsp;s per tick,
            noticeably weaker quality.
          </li>
        </ul>
        <p>
          Once the pull finishes you can sanity-check with{" "}
          <code className="text-[11px]">
            ollama run llama3.1 &quot;Return JSON: {"{ok:true}"}&quot;
          </code>
          .
        </p>

        <p className="font-medium pt-2">Point Meeting Recorder at Ollama</p>
        <ol className="list-decimal pl-5 space-y-1">
          <li>
            <strong>Settings → Workflow → Live Co-Pilot</strong>{" "}
            → flip on.
          </li>
          <li>
            A new <strong>Live Co-Pilot model</strong> card appears
            immediately below the Workflow card. Enable{" "}
            <em>Use a different model for live ticks</em>.
          </li>
          <li>
            Provider: <strong>OpenAI-compatible</strong>.
          </li>
          <li>
            Model id: the exact name from{" "}
            <code className="text-[11px]">ollama list</code> (typically{" "}
            <code className="text-[11px]">llama3.1</code> or{" "}
            <code className="text-[11px]">llama3.1:latest</code>).
          </li>
          <li>
            Base URL:{" "}
            <code className="text-[11px]">http://localhost:11434/v1</code>
            .
          </li>
          <li>
            API key: anything non-empty (e.g.{" "}
            <code className="text-[11px]">ollama</code>). Ollama ignores
            it; the OpenAI SDK we use just won&apos;t construct without
            one.
          </li>
          <li>Save Settings.</li>
        </ol>

        <p className="font-medium pt-2">Verify it&apos;s actually hitting Ollama</p>
        <p>
          Start a recording with Co-Pilot on. The live ticks should
          arrive in the Co-Pilot panel within ~45 seconds. To confirm
          where each tick is going, three checks:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            Tail{" "}
            <code className="text-[11px]">
              %LOCALAPPDATA%/Ollama/server.log
            </code>{" "}
            (Windows) or{" "}
            <code className="text-[11px]">~/.ollama/logs/server.log</code>{" "}
            (macOS) — every tick produces a{" "}
            <code className="text-[11px]">POST /api/chat</code> line.
          </li>
          <li>
            Run <code className="text-[11px]">ollama ps</code> while a
            tick is in flight — you&apos;ll see your model loaded with
            its memory footprint.
          </li>
          <li>
            Anthropic&apos;s console (
            <a
              href="https://console.anthropic.com"
              target="_blank"
              rel="noreferrer"
              className="text-primary hover:underline"
            >
              console.anthropic.com
            </a>{" "}
            → Usage) should show <em>no</em> spike during the recording
            and a brief burst right after Stop (the post-meeting
            extractions still run on the main provider).
          </li>
        </ul>

        <p className="font-medium pt-2">Two-provider configuration recap</p>
        <p>
          The right setup for most users is{" "}
          <strong>main provider = Anthropic Claude (Haiku 5.5)</strong>{" "}
          for post-meeting summaries (it has vision and reads
          screenshots) and{" "}
          <strong>Live Co-Pilot override = Ollama / OpenRouter free</strong>{" "}
          for the in-call ticks. If you set <em>both</em> to Ollama, the
          screenshots you capture during the meeting won&apos;t show up
          in the summary — Ollama text models are text-only and the app
          silently drops images for OpenAI-compatible providers.
        </p>
        <Tip>
          <strong>If ticks go quiet partway through a long call</strong>,
          your local model is likely responding slower than the tick
          timeout (common as the conversation grows or the machine gets
          busy). The Co-Pilot panel now <em>tells</em> you when this
          happens (&ldquo;model is responding too slowly&rdquo; /
          &ldquo;can&apos;t reach its model&rdquo;) instead of going
          blank. The app already feeds each tick only the last ~4-5
          minutes of conversation and gives local models a longer timeout
          than cloud, so this is rare — but if it persists, a smaller/
          faster model (<code className="text-[11px]">llama3.2:3b</code>),
          freeing up GPU/CPU, or pointing the live model at Anthropic
          Haiku will keep it snappy.
        </Tip>
      </>
    ),
  },
  {
    id: "clients",
    title: "Clients & Projects",
    content: (
      <>
        <p>
          Clients are the top-level organizational unit. Projects live <strong>inside</strong>{" "}
          clients — every project belongs to exactly one client. Tag meetings to unlock the Client
          Dashboard, filtered Follow-Ups, and Prep Briefs.
        </p>
        <p><strong>Client workflow:</strong></p>
        <ol className="list-decimal pl-5 space-y-2">
          <li>Clients tab → click <strong>+</strong> (top of the client list) to create a new client.</li>
          <li>You&apos;ll be prompted to tag meetings. Select the ones that belong, click <strong>Apply Tag</strong>.</li>
          <li>Use <strong>AI Suggest</strong> to let Claude scan your history and propose which meetings likely belong to this client. High-confidence ones are pre-selected.</li>
          <li>Use <strong>Rename</strong> to rename the client across every tagged meeting at once.</li>
        </ol>
        <p className="mt-3"><strong>Projects (nested under the selected client):</strong></p>
        <ol className="list-decimal pl-5 space-y-2">
          <li>Pick a client, then click <strong>+ New Project</strong> in the Projects card.</li>
          <li>Projects appear as chips — click one to filter the meetings list and stat cards to just that project.</li>
          <li>Click <strong>Tag to {"{project}"}</strong> to assign meetings. The dialog only shows meetings that already belong to the current client — projects can never cross client boundaries.</li>
          <li>Click <strong>Rename Project</strong> to rename within just this client (a project with the same name under a different client is unaffected).</li>
        </ol>
        <Tip>
          You can also tag Client + Project directly in the Record view, in any session&apos;s
          Overview tab, or when stopping a recording — all three converge on the same session
          metadata.
        </Tip>

        <p className="mt-4 font-medium">Designated Folder (per client auto-export):</p>
        <p>
          Each client has a <strong>Designated Folder</strong> card. Click <strong>Browse…</strong>
          to pick a folder (opens a native Windows folder picker), or paste a path. Once set,
          every session tagged to that client auto-copies its artifacts there after processing:
          WAV (on stop or import), transcript, summary, action items, decisions, and requirements.
          No more manually shuffling files into client folders.
        </p>
        <Tip>
          The copy happens in the background — failures are logged but never block the main
          flow, so a missing network share or a permission glitch won&apos;t stop a recording
          from saving. Leave the field blank to disable auto-routing for that client.
        </Tip>
      </>
    ),
  },
  {
    id: "ai-assistant",
    title: "Ask an AI assistant about your meetings",
    content: (
      <>
        <p>
          <strong>Settings → Templates &amp; Integrations → AI assistant access.</strong>
          Connect Claude Desktop, Claude Code, Cursor or VS Code to this app and ask
          questions across every meeting you have recorded — and every document in your
          clients&apos; Knowledge Folders — in plain English.
        </p>
        <p>Set up, once per tool:</p>
        <ol className="list-decimal pl-5 space-y-1">
          <li><strong>Turn on</strong> — first time only. Installs the connection library
            into the app&apos;s own Python.</li>
          <li>Pick your tool, then click <strong>Set up</strong>. The app writes that
            tool&apos;s config for you — your other settings are kept and the file is backed
            up first.</li>
          <li><strong>Quit that tool completely and reopen it.</strong> Closing the window is
            not quitting: on Windows, right-click its system-tray icon and choose Quit, or
            end it in Task Manager. A tool that was already running is still holding the
            config from before you pressed the button.</li>
        </ol>
        <Tip>
          <strong>Every tool is configured separately.</strong> Setting up Claude Code does
          not set up Claude Desktop. Each button on the card shows that tool&apos;s own state —
          a tick when it is set up, an amber warning when it is set up but pointing at paths
          that have moved.
        </Tip>
        <Tip>
          <strong>Did it work?</strong> The card reports when an AI assistant last called the
          app. Ask your tool a question and that line updates. If it still says nothing has
          used it, the tool did not restart properly — that is the first thing to check, not
          the config.
        </Tip>
        <p>
          <strong>Where it works:</strong> any AI tool running on the <em>same computer</em>
          as this app. <strong>Not</strong> claude.ai in a browser, and not Claude on your
          phone — those run on someone else&apos;s machines, and this is a program on your
          disk. For those, connect the AI Context Hub (below). What a tool returns goes to the
          model your assistant uses.
        </p>
        <p>Worth asking:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li><em>What do I still owe anyone?</em> — outstanding commitments, overdue first,
            with the meeting to cite.</li>
          <li><em>What did we agree with [client] about pricing, and when?</em></li>
          <li><em>What did we promise [client] that we haven&apos;t delivered?</em></li>
          <li><em>What did we never get an answer to from [client]?</em> — the most useful
            question here, and the one nobody thinks to ask.</li>
        </ul>
        <Tip>
          Everything it can do is <strong>read-only</strong>. Nothing an assistant reaches
          can delete a recording, edit a session, or change a setting.
        </Tip>
      </>
    ),
  },
  {
    id: "context-hub",
    title: "Send meetings to the AI Context Hub",
    content: (
      <>
        <p>
          The AI Context Hub is a shared memory for AI tools. Connected, the app sends each
          processed meeting there, so an assistant on any computer knows what was agreed.
        </p>
        <ol className="list-decimal pl-5 space-y-1">
          <li>In the hub, create a personal access token (Connect AIs, Advanced: access
            tokens).</li>
          <li>Here, open <strong>Settings → Templates &amp; Integrations → AI Context
            Hub</strong> and enter the hub address and the token. Leave the workspace ID empty
            to use your personal workspace.</li>
          <li>Click <strong>Connect</strong>. Once is enough for all clients.</li>
          <li>Click <strong>Send past meetings</strong> to send what you already have. The card
            shows how far it is, what did not arrive and why, and when it has finished. Keep the
            app open until then.</li>
        </ol>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Sent:</strong> summary, decisions, open questions, open action items and
            the names of who was there. Never the transcript, audio or email addresses. The end
            of a very long summary may be left out there; it stays whole in the app.</li>
          <li><strong>Each client gets its own hub project.</strong> A meeting without a client
            is not sent.</li>
          <li><strong>Changes follow.</strong> Name a speaker or process a meeting again, and
            its record is corrected. A record you edited or deleted on the hub is left as it
            is.</li>
          <li><strong>It is read back.</strong> Prep Brief and the Live Co-Pilot use what the
            client&apos;s hub project says.</li>
        </ul>
      </>
    ),
  },
  {
    id: "templates",
    title: "Summary Templates",
    content: (
      <>
        <p>
          <strong>Settings → Summary Templates</strong> is the prompt library that powers the
          Summarize action. Each template is a named prompt Claude (or your chosen provider)
          follows when you click Summarize on a session. <strong>Eighteen ship by default</strong>,
          grouped by who runs the meeting, and every one of them is editable.
        </p>
        <p>
          <strong>Pick the one that matches the meeting, not the client.</strong> The template
          decides what survives: run a pricing call through a technical template and you get a
          faithful record of the architecture and no trace of the discount that was offered
          out loud.
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Pre-sales / solutioning</strong> — General, Requirements Gathering,
            Design Review, Sprint Planning, Stakeholder Update.</li>
          <li><strong>Delivery</strong> — Delivery Kickoff, Technical Working Session,
            UAT &amp; Defect Triage, Go-Live Readiness, Hypercare Review, Change Request
            Scoping. UAT &amp; Defect Triage is the one that populates the defect register.</li>
          <li><strong>Account management</strong> — Qualification Call, Executive Briefing,
            Solution Demo, Pricing &amp; Commercial, Account Review / QBR, Competitive
            Displacement, Sales-to-Delivery Handoff.</li>
        </ul>
        <Tip>
          <strong>Qualification Call is not Requirements Gathering.</strong> The second is about
          what a system must do; the first is about whether there is a deal — budget authority,
          compelling event, who else is being looked at. They are deliberately separate, and
          picking the wrong one loses whichever half you needed.
        </Tip>
        <Tip>
          <strong>Sales-to-Delivery Handoff earns its keep on its own.</strong> Its job is to
          surface the gap between what was promised verbally during the sale and what the signed
          scope actually covers. That gap is where delivery escalations come from, and it is
          invisible to everyone except the person who sat in both rooms.
        </Tip>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Edit a template</strong> — click the row. Change the prompt to match how
            your meetings actually go (e.g. extend Requirements Gathering to also ask about
            existing IVR providers, current call volume, hours of operation).</li>
          <li><strong>Reset to default</strong> — edited defaults show a small &quot;edited&quot;
            badge. Click the revert icon (🔄) to restore the prompt that shipped with the app.</li>
          <li><strong>New template</strong> — click <strong>New</strong> to add your own. Great
            for recurring meeting types that don&apos;t match a default — &quot;SOW Kickoff&quot;,
            &quot;Customer Onboarding,&quot; &quot;Post-Mortem,&quot; etc. Once saved it appears in
            the Template dropdown in the Record view and the Session Detail dialog.</li>
          <li><strong>Delete / hide</strong> — defaults are <em>hidden</em> when deleted (the
            prompt stays on disk so you can undelete by re-creating with the same name).
            User-created templates are fully removed.</li>
        </ul>
        <Tip>
          Templates are stored in <code>%LOCALAPPDATA%\MeetingRecorder\summary_templates.json</code>.
          Backup that file if you want to move templates between machines.
        </Tip>
        <Tip>
          <strong>Only the Summarize action uses templates.</strong> Action Items, Decisions,
          Requirements, and Prep Brief use fixed prompts that aren&apos;t exposed in the UI —
          those outputs are structured enough that customization rarely helps. Edit the summary
          prompt to focus the free-form narrative.
        </Tip>
      </>
    ),
  },
  {
    id: "ai-provider",
    title: "AI Provider & Models",
    content: (
      <>
        <p>
          <strong>Settings → AI Models → AI Provider</strong> picks which LLM family handles
          summaries, action items, decisions, requirements, speaker identification, and prep
          briefs. Pick one, set the model, click Save.
        </p>

        <div className="rounded-md border bg-muted/40 p-4 space-y-3 text-sm mt-3">
          <div>
            <div className="font-medium">Anthropic — Claude (paid, best quality)</div>
            <p className="text-muted-foreground pl-3">
              Uses the native Anthropic SDK and your <code>sk-ant-api03-...</code> key. Model
              presets: Haiku 5.5 (default, usually a cent or less per meeting), Sonnet 5.5 (~20×
              the cost) and Opus 5.5 (~40×). With a key, the list shows every model it can use.
              Pick Haiku unless you have a specific quality need.
            </p>
          </div>
          <div>
            <div className="font-medium">OpenRouter — free-tier large models</div>
            <p className="text-muted-foreground pl-3">
              Gateway that exposes free-tier quotas for Llama 3.3 70B, Gemini 2.0 Flash, Qwen
              2.5 72B, DeepSeek R1, and Mistral Small. Get a free key at{" "}
              <a href="https://openrouter.ai/settings/keys" target="_blank" rel="noreferrer" className="text-primary hover:underline">openrouter.ai/settings/keys</a>.
              Free-tier models have rate limits (roughly 50 requests/day across all free models
              combined) but cost $0. Paid models (Claude pass-through, GPT-4o, etc.) are also
              available if you add credits.
            </p>
          </div>
          <div>
            <div className="font-medium">Ollama — local, offline, zero cost</div>
            <p className="text-muted-foreground pl-3">
              Runs a model on your machine. Install Ollama from{" "}
              <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className="text-primary hover:underline">ollama.com</a>,
              run <code className="text-[11px]">ollama pull llama3.1</code> (or any model
              you&apos;ve seen listed on <a href="https://ollama.com/library" target="_blank" rel="noreferrer" className="text-primary hover:underline">ollama.com/library</a>),
              confirm it&apos;s serving on <code>http://localhost:11434</code>, then in Settings
              pick Ollama and type the model tag (e.g. <code>llama3.1</code>, <code>phi3</code>).
              No API key. Nothing leaves your machine. Quality is lower than Claude/GPT-4 but
              zero-friction for sensitive recordings.
            </p>
          </div>
          <div>
            <div className="font-medium">Custom OpenAI-compatible</div>
            <p className="text-muted-foreground pl-3">
              Any service that implements the OpenAI Chat Completions protocol: LM Studio, vLLM,
              LocalAI, Groq, Together.ai, Cerebras, self-hosted. Paste the <code>.../v1</code>
              base URL, the API key the provider gave you, and the model id.
            </p>
          </div>
        </div>

        <Tip>
          <strong>Changing provider doesn&apos;t rewrite old sessions.</strong> Summaries and
          extractions are saved as-is. To re-process an old session with a new provider, open
          it and click the AI Action button again — it&apos;ll overwrite with the new output.
        </Tip>
        <Tip>
          The <strong>Model</strong> field always accepts a free-form value. If a model isn&apos;t
          in the preset dropdown (new OpenRouter release, custom fine-tune, niche Ollama tag),
          pick &quot;Custom (type your own)&quot; from the dropdown and paste the exact model id.
        </Tip>
      </>
    ),
  },
  {
    id: "workflow",
    title: "Workflow Automation",
    content: (
      <>
        <p>In <strong>Settings &gt; Workflow</strong>:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Auto-record from calendar</strong> — see the toggle in the Upcoming Meetings card on the Record view. Starts recording automatically at each meeting&apos;s scheduled start (filters: skip all-day events, require a Teams/Zoom/Meet/Webex/GoToMeeting/BlueJeans/Whereby link). Auto-stop is handled by the existing silence + overrun watchdog with the meeting&apos;s scheduled end pre-filled. Manual recordings always win.</li>
          <li><strong>Auto-process after stop</strong> — transcribe → speaker-diarize → summary → action items → decisions → requirements all run automatically when you stop recording. Each stage is independent; a failure on one (rate-limit on Claude, etc.) doesn&apos;t stop the others.</li>
          <li><strong>Auto-draft follow-up email</strong> — after processing, the AI writes an email to each person who has something to do, with their action items and the meeting context, and saves it as a draft. You review and hit Send. Uses Classic Outlook on Windows, and Mail or Outlook on a Mac.</li>
          <li><strong>Launch on Windows startup</strong> (on a Mac: Launch on login) — on Windows, adds a shortcut to the Startup folder via in-process COM (no subprocess at all since v2.0.14 — eliminates the occasional CMD flash and the AV-kill risk on locked-down laptops).</li>
        </ul>
        <Tip>
          You can also trigger follow-up drafts manually from the Session Overview tab — click
          <strong> Draft follow-up emails</strong>. This is the best path if you want to review
          action items before Claude drafts the emails.
        </Tip>
      </>
    ),
  },
  {
    id: "sync-across-devices",
    title: "Sync Across Devices",
    content: (
      <>
        <p>
          Every computer records to a folder on its own disk, and a{" "}
          <strong>Session Archive</strong> keeps the libraries the same. It is a folder your
          cloud client (iCloud Drive, OneDrive, Google Drive, Dropbox) already syncs. After
          each processed meeting the app copies the transcript, summary, action items,
          decisions and requirements there, and reads back what the other computer put in.
          Your client names and summary templates travel too. Audio is never copied.
        </p>
        <Warn>
          <strong>Don&apos;t put the Recordings Folder itself in a cloud folder.</strong>{" "}
          Recording writes large files in real time, and a cloud folder can stall them and
          freeze the recording. Earlier versions of this guide suggested it. If yours is in
          one, choose a local folder and use the Session Archive instead.
        </Warn>
        <p className="font-medium mt-3">On each computer</p>
        <ol className="list-decimal pl-5 space-y-2">
          <li>Make sure your cloud client is signed in and syncing, and make an empty folder in
            it for the archive. On the second computer, wait until that folder has arrived.</li>
          <li>Open <strong>Settings → Setup → Session Archive</strong>, click{" "}
            <strong>Browse…</strong> and choose that folder.</li>
          <li>Click <strong>Save Settings</strong>. The card says what is in sync, and{" "}
            <strong>Sync now</strong> does it at once.</li>
        </ol>
        <p>
          Each client&apos;s Designated Folder and Knowledge Folder are set per computer,
          because the same folder has a different path on each.
        </p>
        <Tip>
          <strong>Only want the finished text in a shared folder?</strong> Use{" "}
          <strong>Cloud Mirror</strong> under Settings → Setup → Recordings Folder. It copies
          the results into a folder per client and reads nothing back.
        </Tip>
        <Tip>
          <strong>Speaker profiles stay per-machine.</strong> Voice fingerprints
          (<code>speaker_profiles.json</code>) live outside the recordings folder and don&apos;t
          sync. They&apos;re tied to the mic hardware that captured them — a profile trained on
          a Yeti mic may not match the same person captured through a MacBook&apos;s built-in
          array, so syncing them across mics would produce false positives. Re-enroll on each
          device as you record there.
        </Tip>
        <Warn>
          <strong>The newer copy wins.</strong> If you change the same meeting on two computers
          before they have synced, the later change replaces the other one. Syncing takes
          minutes, not seconds.
        </Warn>
      </>
    ),
  },
  {
    id: "notifications",
    title: "Notifications & Reliability",
    content: (
      <>
        <p className="font-medium">Unprocessed session alerts</p>
        <p>
          If you record a meeting but don&apos;t process it (or auto-process is off), the sidebar
          shows a badge with the unprocessed count. On the first time a new unprocessed session
          appears, Windows fires a toast notification so you don&apos;t forget — click it to jump
          straight to the Sessions list.
        </p>
        <p className="font-medium mt-4">Crash recovery (v2.0.10+)</p>
        <p>
          If the backend dies mid-stop (power loss, force-quit, OS kill), the next backend start
          scans for orphan <code>_recording_&lt;ID&gt;.wav</code> / <code>_loopback_&lt;ID&gt;.wav</code>
          temp files and merges them into proper sessions labeled &quot;Recovered Session &lt;ID&gt;&quot;.
          Transcribe them like any other session. The audio is intact.
        </p>
        <p className="font-medium mt-4">Streaming merge (v2.0.10+)</p>
        <p>
          The stop handler streams mic + loopback through a 10-second-block merge pipeline instead of
          loading both WAVs fully into RAM. Peak memory is ~10 MB regardless of recording length — a
          3-hour meeting is no more memory-intensive than a 3-minute one. The access-violation crashes
          on long recordings are gone.
        </p>
        <p className="font-medium mt-4">GPU transcription (v2.0.11+)</p>
        <p>
          When CUDA torch is installed and a CUDA-capable GPU is detected, <code>faster-whisper</code>
          runs on GPU with <code>float16</code> precision — 36-minute meetings transcribe in under a
          minute on an RTX 2070 SUPER. CPU-only machines are unchanged: <code>int8</code> on CPU, same
          behaviour as ever.
        </p>
        <Tip>
          Check <code>%LOCALAPPDATA%\MeetingRecorder\backend.log</code> for the device the backend
          actually picked — the line reads <code>faster-whisper model loaded on cuda (float16)</code>
          or <code>... on cpu (int8)</code>.
        </Tip>
      </>
    ),
  },
  {
    id: "retention",
    title: "Retention",
    content: (
      <>
        <p>
          Audio WAV files are bulky (~230 MB per hour). Retention auto-deletes old audio while
          keeping transcripts, summaries, and everything else forever.
        </p>
        <p>Two thresholds in <strong>Settings &gt; Retention</strong>:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Processed audio</strong> — delete N days after transcription (default 7).</li>
          <li><strong>Unprocessed audio</strong> — delete M days after recording (default 30).</li>
        </ul>
        <Tip>
          Click <strong>Clean up now</strong> to run retention immediately.
          Transcripts / summaries / action items / decisions / requirements are <strong>never</strong> deleted.
        </Tip>
        <Tip>
          <strong>Retention also sweeps the WAV copies in client Designated Folders.</strong>
          When a recording is processed and exported to <code>C:\Users\...\Clients\Acme</code>,
          both the original under <code>recordings\</code> and the copy in the client folder age
          out on the same schedule. Text exports (transcript, summary, action items) stay behind
          in the client folder so you keep a permanent archive — only the bulky audio goes.
        </Tip>
      </>
    ),
  },
  {
    id: "whisper-models",
    title: "Whisper Models",
    content: (
      <>
        <p>
          Whisper transcribes your audio entirely on your machine — no cloud call, no data leaves.
          Picking a model is a tradeoff between speed and transcript quality. Change in{" "}
          <strong>Settings → AI Models → Whisper Model</strong>.
        </p>
        <table className="w-full text-xs mt-3 border-collapse">
          <thead>
            <tr className="border-b text-left">
              <th className="py-1.5 pr-3">Model</th>
              <th className="py-1.5 pr-3">Size</th>
              <th className="py-1.5 pr-3">Speed (30-min on CPU)</th>
              <th className="py-1.5">Quality</th>
            </tr>
          </thead>
          <tbody className="text-muted-foreground">
            <tr className="border-b">
              <td className="py-1.5 pr-3"><code>tiny</code></td>
              <td className="py-1.5 pr-3">~39 MB</td>
              <td className="py-1.5 pr-3">~30s</td>
              <td className="py-1.5">Rough — misses words, bad at names</td>
            </tr>
            <tr className="border-b">
              <td className="py-1.5 pr-3"><code>base</code></td>
              <td className="py-1.5 pr-3">~74 MB</td>
              <td className="py-1.5 pr-3">~1 min</td>
              <td className="py-1.5">Fair — noticeable errors</td>
            </tr>
            <tr className="border-b bg-primary/5">
              <td className="py-1.5 pr-3"><code>small</code> <strong className="text-primary">(default)</strong></td>
              <td className="py-1.5 pr-3">~244 MB</td>
              <td className="py-1.5 pr-3">~2-3 min</td>
              <td className="py-1.5 text-foreground">Good — the sweet spot for most meetings</td>
            </tr>
            <tr className="border-b">
              <td className="py-1.5 pr-3"><code>medium</code></td>
              <td className="py-1.5 pr-3">~769 MB</td>
              <td className="py-1.5 pr-3">~5-7 min</td>
              <td className="py-1.5">Very good — noisy rooms, phone audio, light accents</td>
            </tr>
            <tr>
              <td className="py-1.5 pr-3"><code>large</code></td>
              <td className="py-1.5 pr-3">~1.5 GB</td>
              <td className="py-1.5 pr-3">~10-15 min</td>
              <td className="py-1.5">Best — nails proper nouns, heavy accents, jargon</td>
            </tr>
          </tbody>
        </table>
        <Tip>
          <strong>With GPU acceleration enabled</strong>, everything above is roughly 10× faster.
          <code>large</code> becomes ~1-2 min for a 30-min meeting, which makes it essentially
          free to use — jump straight to <code>large</code> if you&apos;ve enabled CUDA or DirectML.
        </Tip>
        <p className="mt-3">
          Models are downloaded on first use into <code>%USERPROFILE%\.cache\huggingface</code>,
          which is one-time per model. Switching models is just a Settings change + app restart.
        </p>
        <Tip>
          <strong>Domain terminology fixes the jargon problem.</strong> Whisper
          mangles dense terms — &quot;Genesys&quot; → &quot;Genesis&quot;,
          &quot;UCCX&quot; → &quot;you see ex&quot;, &quot;CCaaS&quot; →
          &quot;see-cass&quot; — and every mistranscription poisons the
          downstream summary and extractions. <strong>Settings → Domain
          terminology</strong> ships seeded with a curated Solutions Architect
          / CCaaS / cloud / sales vocabulary that biases the transcriber
          toward the right spelling, plus a list of specific mis-hears it
          corrects after the fact. Edit the lists to add your clients&apos;
          names and your own acronyms. Applies to the next recording you
          process — no model change or restart needed.
        </Tip>
      </>
    ),
  },
  {
    id: "cost",
    title: "Cost",
    content: (
      <>
        <p>
          Cost depends on the AI Provider you pick (Settings → AI Provider).
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>Anthropic / Claude Haiku 5.5</strong> (default) — ~$0.10/M input, $0.50/M
            output, and more for very long prompts. A full extraction pipeline for a typical
            meeting usually costs a cent or less.</li>
          <li><strong>Anthropic / Claude Sonnet 5.5</strong> — ~20× Haiku cost, higher quality.
            Worth it for dense design reviews where nuance matters.</li>
          <li><strong>OpenRouter free-tier</strong> (Llama 3.3 70B, Gemini 2.0 Flash, Qwen 2.5
            72B, DeepSeek R1, Mistral Small) — $0. Rate-limited to ~50 requests/day across
            free models; you&apos;ll hit the limit if you bulk-process many meetings in one sitting.</li>
          <li><strong>Ollama</strong> (local) — $0, no rate limit, runs on your CPU/GPU. Quality
            varies by model but for summaries of your own meetings it&apos;s typically fine.</li>
        </ul>
        <Tip>
          Transcription (Whisper) and speaker diarization (Pyannote) are already 100% local —
          they don&apos;t cost anything regardless of AI Provider. Only the summary/extraction
          calls route through the chosen provider.
        </Tip>
      </>
    ),
  },
  {
    id: "troubleshoot",
    title: "Troubleshooting",
    content: (
      <>
        <dl className="space-y-4">
          <div>
            <dt className="font-medium text-sm">Only my voice was recorded</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Windows: in the Record view, set System Audio to the speakers or headset you listen
              on. Mac: choose &quot;System audio — all apps&quot;, and allow Meeting Recorder under
              System Settings → Privacy &amp; Security → Screen &amp; System Audio Recording. Then
              stop and restart the recording.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Calendar shows no meetings (Windows)</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              The Upcoming Meetings panel shows the next 7 days. If you genuinely have nothing
              scheduled in that window (common late Friday through Sunday), that&apos;s the
              expected empty state. Otherwise: requires Classic Outlook — New Outlook doesn&apos;t
              support the COM API we use — or the Chrome extension with Outlook on the web. To go
              back to Classic, switch in Outlook settings → File → Info → Toggle off
              &quot;Try the new Outlook&quot;, then restart.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Calendar shows no meetings (macOS)</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              First check System Settings → Privacy &amp; Security → Calendars. Meeting Recorder
              should be listed with its toggle on. If not, launch the app once to trigger the
              permission prompt and click <strong>Allow</strong>. If the toggle <em>is</em> on
              but calendar still shows no meetings: macOS TCC has a stale code-signature entry
              for an older build. Reset and re-grant:
              <pre className="text-xs bg-muted/40 rounded p-2 mt-2 overflow-x-auto"><code>{`tccutil reset Calendar com.joshuarodriguez.meeting-recorder
# Quit Meeting Recorder (Cmd-Q), then:
open "/Applications/Meeting Recorder.app"
# Click Allow on the prompt; calendar populates within ~30 seconds.`}</code></pre>
              v2.3.5+ ad-hoc signs the .app with an identifier-based Designated Requirement
              so this should be a one-time fix on upgrade from a pre-2.3.5 build.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">&quot;Summarization API call failed&quot; error</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Check Settings → AI Provider. Common causes: empty / invalid API key, wrong
              base URL for custom endpoints, Ollama not running, or OpenRouter free-tier daily
              quota hit. The error toast includes the underlying HTTP status and provider
              message — 401 = bad key, 429 = rate-limited, 404 = model id doesn&apos;t exist.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Models failed to load</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Invalid HuggingFace token or un-accepted pyannote terms. Visit
              huggingface.co/pyannote/speaker-diarization-3.1 and huggingface.co/pyannote/segmentation-3.0,
              click &quot;Agree and access repository&quot;, then restart.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">App is slow to start</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              The backend starts in ~2 seconds; AI models load lazily on first use (Whisper +
              Pyannote each take a few seconds). Calendar + audio device enumeration is pre-warmed
              in background threads at launch and cached for 5 min — first UI render should be
              near-instant after the first visit. Check <code>%LOCALAPPDATA%\MeetingRecorder\backend.log</code>
              if it still feels slow.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Mic fails to open</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              The backend automatically retries across sample rates AND host APIs (WASAPI → MME →
              DirectSound → WDM-KS). If every attempt fails the device is truly busy or unplugged
              — close other apps using it (Teams, Zoom, Windows Camera) or pick a different mic.
              Audio device choices persist across launches so you only select once.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">A black console window with &quot;pythonw.exe&quot; in the tab keeps opening</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Fixed in v2.0.19 — caused by certain Intel MKL / OpenMP / CUDA runtimes calling
              <code> AllocConsole()</code> during their init to install a console control handler.
              That creates a visible conhost window titled with the process name. The backend now
              calls <code>FreeConsole()</code> at startup and runs a 2-second watchdog that
              detaches any console a library sneaks in later — the window disappears before you
              see it. If you still see one in v2.0.19+, screenshot it and note the title bar text
              so we can find which DLL is doing it.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">A Windows &quot;pythonw.exe stopped working&quot; dialog pops up</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Different from the black-console issue above — this one is a Windows Error
              Reporting dialog after a crash. Fixed in v2.0.18: <code>SetErrorMode</code>
              suppresses WER dialogs at startup. The Rust watchdog respawns the backend
              automatically. Check <code>%LOCALAPPDATA%\MeetingRecorder\rust.log</code> for the
              exit code — <code>3221225477</code> / <code>0xC0000005</code> means access
              violation (typically corporate AV / EDR scanning a loading DLL).
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Stop button says &quot;fetch failed&quot;</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Every stream close/terminate call is now wrapped with a 2-3s timeout. If a driver
              deadlocks the backend abandons it and returns anyway. If you still hit this, the
              backend log will show which operation exceeded its timeout.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Chrome extension capture returns a short briefing</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              Open <code>chrome://extensions</code> → Meeting Recorder → <em>service
              worker → Inspect</em> and re-run the capture. The worker logs one line per source
              showing the character count, the exit reason
              (<code>target-reached</code> / <code>stable-useful</code> / <code>stable-below-floor</code>),
              and the URL the tab actually landed on. <code>landed_url</code> pointing at
              <code> login.microsoftonline.com</code> means your Outlook/Teams session expired in
              Chrome — open <code>outlook.office.com</code> and <code>teams.microsoft.com</code>{" "}
              in normal tabs, sign in, then retry. <code>stable-below-floor</code> on Teams Chat
              specifically usually means the SPA hadn&apos;t loaded the chat list yet — give it
              a manual click in a normal tab to warm the cache, then retry.
            </dd>
          </div>
          <div>
            <dt className="font-medium text-sm">Chrome extension can&apos;t reach the recorder</dt>
            <dd className="text-sm text-muted-foreground mt-1">
              The extension POSTs to <code>http://127.0.0.1:17645</code>. Make sure the recorder
              is running. If the recorder fell back to a random port (rare — only when another
              app is holding 17645), open <strong>Settings → Chrome Extension</strong>, copy the
              new URL, and paste it into the extension&apos;s Settings page. The token also lives
              there; you only re-paste if you deleted <code>extension-token</code> to rotate it.
            </dd>
          </div>
        </dl>
      </>
    ),
  },
];

export function UsageGuideView({ onLaunchSetup }: { onLaunchSetup?: () => void } = {}) {
  const [active, setActive] = useState(SECTIONS[0].id);
  const section = SECTIONS.find((s) => s.id === active) || SECTIONS[0];

  return (
    <div className="mx-auto max-w-6xl grid grid-cols-1 md:grid-cols-[220px_1fr] gap-6">
      <nav className="space-y-0.5">
        {onLaunchSetup && (
          <button
            onClick={onLaunchSetup}
            className="flex w-full items-center gap-1.5 rounded-md px-2.5 py-2 mb-2 text-sm text-left bg-primary/10 text-primary hover:bg-primary/20 transition-colors font-medium"
          >
            ▶ Launch setup guide
          </button>
        )}
        <div className="mb-2 px-2 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
          Topics
        </div>
        {SECTIONS.map((s) => (
          <button
            key={s.id}
            onClick={() => setActive(s.id)}
            className={`flex w-full rounded-md px-2.5 py-2 text-sm text-left transition-colors ${
              active === s.id
                ? "bg-accent text-accent-foreground font-medium"
                : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
            }`}
          >
            {s.title}
          </button>
        ))}
      </nav>

      <Card>
        <CardContent className="p-8 space-y-4 prose-sm max-w-none">
          <h2 className="text-xl font-bold text-primary mb-4">{section.title}</h2>
          <div className="space-y-3 text-sm leading-relaxed">{section.content}</div>
        </CardContent>
      </Card>
    </div>
  );
}

function Tip({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-md border border-primary/30 bg-accent/50 px-4 py-3 my-3 text-sm">
      <span className="font-medium text-primary">💡 Tip </span>{children}
    </div>
  );
}

function Warn({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-md border border-amber-300 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/40 px-4 py-3 my-3 text-sm text-amber-900 dark:text-amber-200">
      <span className="font-medium">⚠ Note </span>{children}
    </div>
  );
}

// A monospace, scrollable, copy-to-clipboard block for showing a long
// example prompt the user can lift verbatim into M365 Copilot.
function PromptBlock({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard?.writeText(text).then(
      () => {
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      },
      () => { /* clipboard blocked — user can still select+copy manually */ },
    );
  };
  return (
    <div className="relative my-3 rounded-md border bg-muted/40">
      <button
        type="button"
        onClick={copy}
        className="absolute right-2 top-2 z-10 rounded border bg-background px-2 py-1 text-[11px] font-medium text-muted-foreground hover:text-foreground hover:bg-accent transition-colors"
      >
        {copied ? "Copied ✓" : "Copy prompt"}
      </button>
      <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words px-4 py-3 pr-24 text-[12px] leading-relaxed font-mono">
        {text}
      </pre>
    </div>
  );
}


function BtnDesc({ emoji, name, desc }: { emoji: string; name: string; desc: string }) {
  return (
    <div className="flex items-start gap-3">
      <div className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-2.5 py-1 text-xs font-medium shrink-0">
        <span>{emoji}</span>{name}
      </div>
      <span className="text-sm text-muted-foreground">{desc}</span>
    </div>
  );
}
