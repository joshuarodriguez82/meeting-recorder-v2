import { request } from "./client";
import type { PipelinePayload } from "@/lib/activity-log";

export interface AudioDevice {
  index: number;
  name: string;
  max_input_channels?: number;
  max_output_channels?: number;
  channels?: number;
  default_samplerate: number;
}

export interface AudioFormat {
  sample_rate: number;
  bits_per_sample: number;
  channels: number;
}

export interface MicProbe {
  ok: boolean;
  /** Headline for the readiness card. */
  message: string;
  /** Caveat worth surfacing, or null when the open was exactly as asked. */
  detail: string | null;
  /** What actually opened — null on failure, since nothing did. */
  device: number | null;
  channels: number | null;
  samplerate: number | null;
}

export interface AudioSyncRisk {
  // ok=false implies level="warn" and the banner renders.
  ok: boolean;
  // "ok" — both devices use the same shared-mode mix format.
  // "warn" — mismatch detected; drift on long recordings expected.
  // "unknown" — non-Windows or pycaw missing; banner stays hidden.
  level: "ok" | "warn" | "unknown";
  reason: string | null;
  mic_format: AudioFormat | null;
  loopback_format: AudioFormat | null;
  fix_hint: string | null;
}

export interface RecordingStatus {
  is_recording: boolean;
  session_id: string | null;
  started_at: string | null;
  duration_s: number;
  models_ready: boolean;
  models_loading: boolean;
  models_error: string | null;
  // Latest status message from the recording/processing pipeline. This
  // is a write-once mailbox on the backend that is NEVER cleared (see
  // backend Services.current_status) — a terminal message like
  // "Processing complete." stays here indefinitely once work finishes.
  // Do NOT infer "still busy" from this being non-empty; use
  // `is_processing` below for that. Treat this as display text only.
  current_status?: string;
  // Structured view of the same pipeline. `current_status` is the one
  // line a cramped surface can show; this says WHICH stage is running,
  // how many remain, and whether it failed — none of which a sentence
  // could answer. Optional: an older backend omits it and the UI falls
  // back to current_status.
  pipeline?: PipelinePayload;
  // True while the backend is genuinely doing pipeline work (transcribe
  // /diarize, LLM extraction, or finalizing a just-stopped recording).
  // Optional so an older backend that predates this field degrades to
  // "not busy" rather than breaking — see recordingStatus derivation in
  // page.tsx, which combines this with models_loading/is_recording/
  // reachability to decide whether the sidebar spinner should spin.
  is_processing?: boolean;
  // Auto-stop watchdog: zero or more active warnings. Codes are stable
  // per condition (`dead_air`, `meeting_overrun`, `hard_cap_hit`,
  // `dead_air_stop`, `meeting_overrun_stop`) so the frontend can dedupe
  // its native-OS notifications on code, not on message text.
  warnings?: Array<{
    code: string;
    message: string;
    since_seconds: number;
  }>;
  // Set by AutoRecordService when it (rather than the user) started the
  // current recording — the frontend uses it for the "Auto-recording:
  // <subject>" toast/native notification and the persistent
  // recording-badge label. Null on manual recordings.
  auto_record_subject?: string | null;
  // When that meeting starts in the calendar.
  auto_record_start?: string | null;
  // One-shot reason emitted when AutoRecordService had to skip a
  // meeting (e.g. no saved mic device). Backend clears it after one
  // read, so observing a non-null value means "show this to the user
  // once and move on."
  auto_record_skip_reason?: string | null;
  // ── Capture-confidence meters ────────────────────────────────────
  // Live per-stream level (0.0-1.0, dB-mapped — see backend
  // recording_service._rms_to_level) and liveness state, so the UI can
  // show the truth about whether audio is actually being captured
  // instead of relying on "the live transcript is still producing
  // text" as an indirect proxy. All optional: an older backend simply
  // omits them and the meters degrade to not-rendered.
  mic_level?: number;
  system_level?: number;
  // "flowing" = chunks arriving with real audio recently. "silent" =
  // chunks arriving but quiet (muted mic, or only the far end talking —
  // completely normal, NOT a problem). "dead" = no chunks arriving at
  // all. system_state is null when this recording has no system-audio
  // device configured (not a failure, just not applicable).
  mic_state?: "flowing" | "silent" | "dead" | null;
  system_state?: "flowing" | "silent" | "dead" | null;
  // Set only when a stream has been genuinely dead long enough to be a
  // real problem — never for mere silence. See the backend's "silence
  // is not failure" guard.
  capture_warning?: string | null;
  // Stable identity for capture_warning (backend/core/capture_health.py):
  // "mic_dead" | "system_audio_unavailable" | "system_audio_dead". The
  // UI notifies once per code per recording, so the message can change
  // wording without re-notifying, and a new problem still gets through.
  capture_warning_code?: string | null;
}

/** A recap made during the call with the Recap button. */
export interface LiveRecap {
  recap: string;
  /** Seconds into the call the recap covers up to. */
  as_of_s: number;
  /** Live transcript lines it was made from. */
  lines: number;
  generated_at: string;
}

export const recordingApi = {
  // Recording
  recordingStatus: () => request<RecordingStatus>("/recording/status"),
  startRecording: (body: {
    mic_device_index: number | null;
    output_device_index: number | null;
    meeting_name: string;
    template: string;
    client: string;
    project: string;
    attendees: string[];
    // Who called the meeting, from the calendar invite's organiser
    // field — set when the recording was started from a calendar tile
    // (record-view.tsx's `useMeeting`), omitted for an ad-hoc one. The
    // backend puts it at the head of the speaker-identification roster
    // (backend/core/speaker_roster.py). Worth sending even though
    // `attendees` exists: an extension-sourced calendar can only ever
    // scrape the organiser out of Outlook Web's grid label, so for
    // those meetings `attendees` is [] and this is the whole roster.
    organizer?: string;
    // ISO datetime when the calendar meeting is scheduled to end.
    // Optional; only meaningful when the recording was started from a
    // calendar tile. The backend's auto-stop watchdog uses this for
    // the meeting-overrun trigger.
    scheduled_end_iso?: string;
    // Conference room mode: skip system-audio loopback entirely (mic
    // captures everyone in the room, nobody is on speakers). Backend
    // ignores output_device_index when this is true.
    conference_room_mode?: boolean;
  }) =>
    request<{ session_id: string }>("/recording/start", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  stopRecording: () =>
    request<{ session_id: string; audio_path: string }>("/recording/stop", {
      method: "POST",
    }),
  // In-call Recap button: a recap of every line transcribed so far.
  recordingRecap: () =>
    request<LiveRecap>("/recording/recap", { method: "POST" }),
  latestRecordingRecap: () =>
    request<LiveRecap | Record<string, never>>("/recording/recap"),
  // Notes typed during the call, onto the recording's own session.
  // `base` is what the panel last loaded or saved, so a Co-Pilot "Save
  // to my notes" appended meanwhile is kept, not overwritten.
  recordingNotes: () => request<{ notes: string }>("/recording/notes"),
  /** 409 when that recording is over, whatever records now. */
  saveRecordingNotes: (notes: string, base: string, sessionId: string) =>
    request<{ notes: string }>("/recording/notes", {
      method: "PUT",
      body: JSON.stringify({ notes, base, session_id: sessionId }),
    }),
  // Full live-transcript segment history for the active recording.
  // Lets the LiveTranscriptPanel rehydrate after a tab switch instead
  // of starting empty and only catching segments published from that
  // moment forward. Returns 409 when no recording is active.
  transcriptHistory: () =>
    request<{ segments: Array<{ start: number; end: number; text: string; speaker?: string }> }>(
      "/recording/transcript/history",
    ),
  // Screenshots — destination dir comes from the backend (it owns the
  // per-session folder + bookkeeping); the actual capture happens in
  // the Tauri/Rust shell, then we register the saved path here.
  getScreenshotDir: () =>
    request<{ dir: string; session_id: string | null }>(
      "/recording/screenshot/dir"),
  attachScreenshot: (path: string) =>
    request<{ ok: boolean; count: number }>("/recording/screenshot", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  // "Never auto-record this meeting" list. Two layers: exact `subjects`
  // (a recurring series stays blocked on every occurrence) and
  // case-insensitive substring `patterns` (e.g. "canceled" catches
  // "Canceled: Weekly Sync" and any other meeting whose title contains
  // the word). The backend returns both on every mutation.
  getAutoRecordBlocklist: () =>
    request<{ subjects: string[]; patterns: string[] }>(
      "/auto-record/blocklist"),
  addAutoRecordBlocklist: (subject: string) =>
    request<{ ok: boolean; subjects: string[]; patterns: string[] }>(
      "/auto-record/blocklist", {
        method: "POST",
        body: JSON.stringify({ subject }),
      }),
  removeAutoRecordBlocklist: (subject: string) =>
    request<{ ok: boolean; subjects: string[]; patterns: string[] }>(
      "/auto-record/blocklist", {
        method: "DELETE",
        body: JSON.stringify({ subject }),
      }),
  addAutoRecordBlocklistPattern: (pattern: string) =>
    request<{ ok: boolean; subjects: string[]; patterns: string[] }>(
      "/auto-record/blocklist/patterns", {
        method: "POST",
        body: JSON.stringify({ subject: pattern }),
      }),
  removeAutoRecordBlocklistPattern: (pattern: string) =>
    request<{ ok: boolean; subjects: string[]; patterns: string[] }>(
      "/auto-record/blocklist/patterns", {
        method: "DELETE",
        body: JSON.stringify({ subject: pattern }),
      }),
  // Audio devices
  // Open the selected mic, release it, and report. Backs the Record
  // tab's readiness indicator, which used to go green whenever a device
  // was merely SELECTED — it had never been opened, so the app asserted
  // a readiness it had not tested and Start Recording was where anyone
  // found out (field report 2026-09-09).
  probeMic: (index: number) =>
    request<MicProbe>(`/audio/probe-mic?index=${index}`, { method: "POST" }),
  // refresh=true re-scans the hardware first, so a headset connected
  // since launch appears (skipped while recording — `refreshed` says).
  getAudioDevices: (refresh = false) =>
    request<{ input: AudioDevice[]; output: AudioDevice[]; refreshed?: boolean }>(
      `/audio/devices${refresh ? "?refresh=true" : ""}`),
  // Mic↔loopback format mismatch check. Backed by WASAPI on Windows
  // (pycaw); returns level="unknown" on macOS / Linux where the OS
  // handles format conversion transparently. The Record-view banner
  // only renders when level === "warn".
  getAudioSyncRisk: (mic: string, loopback: string) =>
    request<AudioSyncRisk>(
      "/audio/sync-risk?mic=" + encodeURIComponent(mic) +
      "&loopback=" + encodeURIComponent(loopback)),
  // Auto-record loop status. `enabled` mirrors Settings.auto_record_enabled;
  // `running` confirms the backend loop is actually live (they can briefly
  // disagree during a settings toggle). `next_event` is null when nothing
  // qualifies in the next 24h.
  getAutoRecordStatus: () =>
    request<{
      enabled: boolean;
      running: boolean;
      next_event: {
        subject: string;
        start: string;
        end: string;
        location: string;
      } | null;
    }>("/recording/auto-status"),
};
