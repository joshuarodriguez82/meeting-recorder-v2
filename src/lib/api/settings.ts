import { request } from "./client";

export interface TemplateEntry {
  name: string;
  prompt: string;
  // True for templates that shipped as built-ins (General, Requirements
  // Gathering, Design Review, Sprint Planning, Stakeholder Update). The
  // UI shows a "Reset to default" button only for these, and delete
  // hides rather than erases so they can be restored.
  is_default: boolean;
  // Original prompt for defaults; null for user-created. Used by the
  // Settings UI to offer "Reset" and to indicate when the current prompt
  // has been edited away from its shipped version.
  default_prompt: string | null;
}

export interface Settings {
  anthropic_api_key: string;
  hf_token: string;
  whisper_model: string;
  // ISO language code for transcription, or "auto" to detect it.
  // Was hardcoded "en" in both transcription paths until 2026-09-02:
  // non-English audio decoded as English, which Whisper does without
  // erroring — fluent, confident, wrong text.
  whisper_language: string;
  max_speakers: number;
  recordings_dir: string;
  email_to: string;
  claude_model: string;
  notify_minutes_before: number;
  auto_process_after_stop: boolean;
  launch_on_startup: boolean;
  auto_follow_up_email: boolean;
  retention_enabled: boolean;
  // Sweep client Knowledge Folders on a timer so documents added after
  // the folder was configured become searchable without anyone
  // remembering to click Reindex. On by default — the embedding model
  // is local (no API spend) and unchanged files are skipped by mtime.
  auto_index_knowledge: boolean;
  // Floored at 5 minutes server-side: a stat() against a Google Drive
  // path is a network round-trip, so a tighter loop is a stat storm
  // with no gain.
  auto_index_interval_minutes: number;
  retention_processed_days: number;
  retention_unprocessed_days: number;
  is_configured: boolean;
  // AI provider selection. "anthropic" uses claude_model + anthropic_api_key;
  // "openai" uses claude_model (reused as the model id), openai_api_key,
  // and openai_base_url (for OpenRouter / Ollama / LM Studio / etc.).
  ai_provider: string;
  openai_api_key: string;
  openai_base_url: string;
  // Streaming live-transcription preview while recording. Default true.
  // When false the live panel doesn't render and the backend doesn't
  // spin up the LiveTranscriber thread (saves CPU).
  live_transcription_enabled: boolean;
  // Auto-screenshot cadence during recording. 0 = off (manual button
  // only). When > 0 the record view fires capture_screenshot on a
  // setInterval while a session is active so summaries include
  // periodic visual context without the user remembering to click.
  auto_screenshot_interval_minutes: number;
  // Auto-stop watchdog. All in minutes except hard_cap_hours; 0 disables
  // each individual trigger. The hard cap is the always-on safety net
  // — defaults to 4 hours so users who forget the recording is running
  // don't end up with overnight files.
  silence_warn_min: number;
  silence_stop_min: number;
  overrun_warn_min: number;
  overrun_stop_min: number;
  hard_cap_hours: number;
  // Calendar-driven auto-start. When true, a backend loop polls the
  // user's calendar every 30s and starts a recording at the scheduled
  // start time of any non-all-day event with a Teams/Zoom/Meet link.
  // Manual recordings always win — auto-start is suppressed while a
  // recording is already in progress.
  auto_record_enabled: boolean;
  // Live in-call co-pilot panel. When true, the Record view polls
  // /recording/copilot/tick every ~45s and renders three short bullet
  // lists alongside the live transcript. Defaults false — costs LLM
  // calls during every recording, so users opt in.
  live_copilot_enabled: boolean;
  // Optional separate LLM for the live co-pilot. Empty strings (the
  // default) mean "reuse the main provider/model/key". Set
  // live_ai_provider="openai" + base_url to point ticks at local
  // Ollama or a free OpenRouter model while the post-meeting summary
  // keeps running on the main (paid) provider.
  live_ai_provider: string;
  live_claude_model: string;
  live_openai_api_key: string;
  live_openai_base_url: string;
  live_anthropic_api_key: string;
  // Active co-pilot persona + meeting-type modifier names. Resolved
  // through the mode / meeting-type libraries (separate from the
  // summary-template library). Default: SA + General.
  live_copilot_mode: string;
  live_copilot_meeting_type: string;
  // Polling intervals (seconds). Wide tick uses the full window
  // (~10 min); hot tick uses ~90s only and biases empty. Hot=0
  // disables the hot tier entirely.
  live_copilot_wide_interval_sec: number;
  live_copilot_hot_interval_sec: number;
  // Free-text the SA pins per-engagement — appended to every co-pilot
  // tick prompt as authoritative role / topic framing. Lets the user
  // tighten suggestions without code changes ("focus on Genesys
  // migration", "client is healthcare, PHI compliance matters").
  copilot_custom_context: string;
  // Opt-in toggle for the "Today" daily-briefing tab. OFF by default —
  // depends on the user running an M365 Copilot scheduled prompt and
  // pasting its output in. When false the Today nav item is hidden and
  // the app lands on Record instead.
  today_view_enabled: boolean;
  // Auto pre-meeting brief: generate + notify before each meeting.
  // OFF by default (one LLM call/meeting). Lead = minutes before start.
  auto_prep_brief_enabled: boolean;
  auto_prep_brief_lead_min: number;
  // Cloud Mirror: root network folder for background per-client session
  // exports (Google Drive / NAS). Empty = off. The recordings folder
  // itself must stay on a LOCAL disk — this is the safe path to cloud.
  cloud_mirror_dir: string;
  // Session Archive: roaming folder for session JSONs (transcript,
  // summary, action items — never audio) so one library shows up on
  // every machine pointed at the same synced folder (iCloud/OneDrive/
  // Drive). Empty = off. Field report 2026-08-07 — this used to only
  // be settable via the SESSION_ARCHIVE_DIR env var; it's a first-class
  // Settings field now with its own card in Settings.
  session_archive_dir: string;
  // Speech-boundary (VAD) chunking for the live transcript instead of
  // fixed 15s windows — the difference between text appearing ~1-3s
  // after someone finishes talking vs ~15s. Default true; false falls
  // back to the legacy fixed-window path (field report 2026-08-10,
  // Zoom notetaker parity).
  live_vad_enabled: boolean;
  // Live per-speaker labelling of the far-end stream — the "Speaker 1 /
  // Speaker 2" badges in the live transcript preview. Default true.
  // False keeps every far-end segment on the plain "them" label and
  // skips all live voice-fingerprinting work. Field report 2026-08-11:
  // one continuous speaker was split across eight labels and a saved
  // colleague's name was attached to the wrong person, so there has to
  // be a way to turn the feature off without giving up live transcription.
  live_speaker_split_enabled: boolean;
  // Device the speaker-identification (pyannote diarization) pipeline
  // loads on. "auto" (default) preserves existing behavior: prefer your
  // GPU (CUDA, then Apple Silicon MPS), else CPU. "cpu" forces CPU —
  // workaround for a field-reported crash where the transcription model
  // and the diarization model both try to use the GPU at the same time,
  // a few seconds after a recording stops. "cuda" forces GPU, falling
  // back to CPU with a warning if no GPU is present.
  diarization_device: "auto" | "cpu" | "cuda" | string;
  // Offline acoustic echo cancellation for the mic channel, applied
  // during finalize (before the mic+loopback mix). Helps when
  // recording with an external mic + speakers instead of a headset:
  // unmuting lets the far-end caller's voice come back out of the
  // speakers and get picked up a second time on the mic, duplicating
  // that speech in the transcript under your own name. Default false
  // — off while this is validated; a rejected/failed attempt always
  // falls back to the untouched mic, so it can never damage a
  // recording, only fail to help.
  echo_cancellation_enabled: boolean;
  // Which calendar source(s) the backend may consult for the Record
  // tab's Upcoming Meetings panel. "auto" (default) merges the local
  // calendar (Outlook COM / macOS EventKit) with Chrome-extension
  // events. "outlook" is local calendar only. "extension" NEVER
  // touches Outlook COM / EventKit — for tenants where that throws a
  // Microsoft sign-in prompt every time the app opens the Record tab.
  // "off" disables calendar data entirely.
  calendar_source: "auto" | "outlook" | "extension" | "off" | string;
}

export interface Terminology {
  // Canonical terms fed into Whisper's initial_prompt to bias decoding.
  terms: string[];
  // Known mis-hears → canonical replacement (applied post-transcription,
  // case-insensitive, word-boundary). Keys are lowercased server-side.
  corrections: Record<string, string>;
}

export const settingsApi = {
  // Templates
  getTemplates: () => request<TemplateEntry[]>("/templates"),
  upsertTemplate: (name: string, prompt: string) =>
    request<TemplateEntry>(`/templates/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ prompt }),
    }),
  deleteTemplate: (name: string) =>
    request<{ ok: boolean }>(`/templates/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  resetTemplate: (name: string) =>
    request<TemplateEntry>(`/templates/${encodeURIComponent(name)}/reset`, {
      method: "POST",
    }),
  loadModels: () =>
    request<{ loading: boolean }>("/models/load", { method: "POST" }),
  // Settings
  getSettings: () => request<Settings>("/settings"),
  saveSettings: (s: Settings) =>
    request<{ ok: boolean }>("/settings", {
      method: "POST",
      body: JSON.stringify(s),
    }),
  // Live free-model roster (OpenRouter). Empty list => UI keeps its
  // bundled fallback. Never throws into the caller's happy path.
  getFreeModels: (provider: string) =>
    request<{ models: { value: string; label: string }[] }>(
      `/models/free?provider=${encodeURIComponent(provider)}`),
  // Live model list for the configured (or query-overridden) AI
  // provider. Polls the provider's own /v1/models (or native
  // equivalent) so new model releases appear in the Settings dropdown
  // without an app update. The UI uses this on Settings open; falls
  // back to its hardcoded GEMINI_MODELS / GROQ_MODELS / etc. lists
  // when source !== "live". Cached server-side for 5 min so opening
  // settings repeatedly doesn't pound the provider.
  getAvailableModels: (
    provider?: string, baseUrl?: string, scope?: "main" | "live",
  ) => {
    // scope="live" routes the backend to read live_* settings keys
    // (live_anthropic_api_key, live_openai_api_key, live_openai_base_url)
    // so the Live Co-Pilot Settings card can populate its own model
    // dropdown without colliding with the main provider's keys.
    const params = new URLSearchParams();
    if (provider) params.set("provider", provider);
    if (baseUrl) params.set("base_url", baseUrl);
    if (scope && scope !== "main") params.set("scope", scope);
    const qs = params.toString();
    return request<{
      models: { value: string; label: string }[];
      source: "live" | "cache" | "empty";
      provider: string;
      error?: string;
      age_seconds?: number;
    }>(`/providers/available-models${qs ? `?${qs}` : ""}`);
  },
  // Domain terminology glossary — biases transcription toward the user's
  // jargon and corrects known mis-hears. Seeded server-side with a
  // curated SA / CCaaS / cloud / sales vocabulary.
  getTerminology: () => request<Terminology>("/terminology"),
  putTerminology: (t: Terminology) =>
    request<Terminology>("/terminology", {
      method: "PUT",
      body: JSON.stringify(t),
    }),
  resetTerminology: () =>
    request<Terminology>("/terminology/reset", { method: "POST" }),
  // Fires a 1-token chat completion against the configured AI provider
  // so the user can validate the key + base URL + model BEFORE the
  // next summarize/extract fails opaquely. Returns ok + latency on
  // success, or ok=false with a verbatim error string. ~10s timeout
  // server-side so a stuck endpoint can't hang the UI.
  testLLMConnection: (scope: "main" | "live" = "main") =>
    request<{
      ok: boolean;
      provider: string;
      model: string;
      scope?: "main" | "live";
      latency_ms: number;
      reply?: string;
      error?: string;
    }>("/diagnostics/llm-test", {
      method: "POST",
      body: JSON.stringify({ scope }),
    }),
};
