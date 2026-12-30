import { request } from "./client";
import type { CoPilotBoardItem, CoPilotTickResponse } from "./copilot";
import type { LiveRecap } from "./recording";

export interface SessionSummary {
  // The background pipeline is running for this session right now
  // (after a recording stops, or an import). Live, from the backend.
  processing_now?: boolean;
  // Set for a meeting imported rather than recorded here (ISO time).
  // Its meeting date can be days back; the list keeps a fresh import
  // on top so it doesn't vanish into the history.
  imported_at?: string | null;
  session_id: string;
  display_name: string;
  started_at: string;
  ended_at: string | null;
  duration_s: number;
  audio_path: string | null;
  audio_exists: boolean;
  has_transcript: boolean;
  has_summary: boolean;
  has_action_items: boolean;
  has_requirements: boolean;
  has_decisions: boolean;
  client: string;
  project: string;
  // How `client` got set. null/undefined = the user typed it (or the
  // session predates auto-tagging). "subject_match" = the client's name
  // was in the meeting title; "domain_history" = attendee email domains
  // matched a client tagged before; "ambiguous" = two different clients
  // matched the title so NOTHING was tagged; "none" = resolution ran and
  // found nothing. The last two carry an empty `client` on purpose —
  // they exist so an untagged auto-recording can explain itself rather
  // than looking broken. `client_source_detail` is the human-readable
  // why, shown beside the client field.
  client_source?: string | null;
  client_source_detail?: string | null;
  action_items: string;
  summary: string;
  decisions: string;
  requirements: string;
  // Attendee emails from the calendar meeting this session was recorded
  // against (if any). Used for the auto-tag-client-from-attendees
  // heuristic in the Record view.
  attendees: string[];
  // Compact speaker_id -> display_name map for sessions where the user
  // has renamed speakers. Used by Follow-ups (and other list views) to
  // resolve owner labels like "SPEAKER_03" back to the real person.
  // Empty / missing when no speakers have been renamed.
  speakers?: Record<string, string>;
  // Audio integrity — set when the WAV duration meaningfully disagrees
  // with the recording window (ended_at - started_at). UI surfaces a
  // warning chip on the session so the user knows the audio is
  // incomplete before they trust the recording. null = healthy.
  audio_integrity_warning?: string | null;
  audio_actual_duration_s?: number | null;
  audio_expected_duration_s?: number | null;
  // Set when backend auto-processing exhausted its retries. UI badges the
  // session so a processing failure is visible instead of the session
  // silently sitting unprocessed. Cleared on a successful (re)process.
  processing_error?: string | null;
  // Read-only sync-integrity finding: mic/system-audio drift or dropped
  // frames vs wall-clock, measured at stop. Informational (no audio
  // altered). null = clean.
  sync_warning?: string | null;
  // Other participants were not recorded: system audio was configured
  // but never delivered, so the transcript and summary are one side of
  // the conversation. A warning, not information — set at stop by
  // backend/core/capture_health.py. null = nothing missing.
  capture_warning?: string | null;
  // How long finalize (WAV merge + optional AEC) took, in seconds —
  // kept separate from duration_s (the capture window). See SessionFull.
  finalize_duration_s?: number | null;
  // Offline AEC decision for this session's finalize. See SessionFull's
  // aec_outcome for the shape and the "requested but no decision" case.
  aec_outcome?: {
    requested: boolean;
    accepted?: boolean | null;
    reason?: string | null;
    erle_db?: number | null;
    residual_delay_ms?: number | null;
  } | null;
  // Finalize-in-progress state (field repro 2026-08-14): distinguishes
  // "audio is still being written by the post-stop finalize subprocess"
  // from "audio is gone" — before this, both looked identical to the
  // UI (audio_exists: false) and a session mid-finalize could be
  // mistaken for a lost recording. See SessionFull's finalize_status
  // for the full four-state contract (adds "queued" — serialized
  // finalize, 2026-08).
  finalize_status?: "finalizing" | "queued" | "failed" | null;
  // Whether echo cancellation is part of the finalize currently
  // running. `aec_outcome` cannot answer this — it only exists once
  // finalize has returned, which is exactly when the progress banner
  // stops being shown. Optional: false for anything written before the
  // field existed, which is the safe direction (a banner that
  // under-claims is cosmetic; one that over-claims is the bug).
  finalize_aec_requested?: boolean;
  finalize_started_at?: string | null;
  finalize_error?: string | null;
}

// One slide or shared screen from an imported video, with what was said
// while it was up (backend/core/slide_notes).
export interface SlideNote {
  slide: number;
  time_s: number;
  path: string;
  title: string;
  summary: string;
  points: string[];
  questions: string[];
  actions: string[];
  discussed: boolean;
}

// "What I missed" — a catch-up brief for a meeting you weren't in
// (backend/core/catch_up).
export interface CatchUpBrief {
  headline: string;
  decisions: string[];
  asks_of_you: string[];
  open_questions: string[];
  changes_since_last: string[];
  worth_hearing: { at: string; why: string }[];
  compared_with: { session_id: string; display_name: string; started_at: string } | null;
}

export interface SessionFull {
  catch_up?: CatchUpBrief | null;
  live_recap?: LiveRecap | Record<string, never> | null;
  slide_notes?: SlideNote[] | null;
  // See SessionSummary.processing_now / imported_at.
  processing_now?: boolean;
  imported_at?: string | null;
  imported_from?: string | null;
  // An imported transcript's named speakers, learned as known voices —
  // or why not (its timing didn't match the recording, too few names).
  voice_learning?: {
    state: "learned" | "skipped";
    learned: { name: string; action: "created" | "linked" | "refined" }[];
    reason?: string;
    word_recall?: number;
    agreement?: number;
  } | null;
  session_id: string;
  display_name: string;
  started_at: string | null;
  ended_at: string | null;
  audio_path: string | null;
  summary: string | null;
  action_items: string | null;
  requirements: string | null;
  decisions: string | null;
  template: string;
  client: string;
  project: string;
  // Provenance for `client` — see SessionSummary.client_source. Present
  // only when the backend resolved the client itself at record-start;
  // cleared the moment the user edits the field by hand.
  client_source?: string | null;
  client_source_detail?: string | null;
  attendees: string[];
  notes: string;
  segments: Array<{ speaker_id: string; start: number; end: number; text: string }>;
  speakers: Record<string, Speaker>;
  // Absolute paths to screenshots captured during the meeting. Persisted
  // with the session and fed to the summarizer as visual context.
  screenshots?: string[];
  // Saved Live Co-Pilot ticks — one entry per coaching pass the panel
  // made during the recording. Persisted with the session so the
  // bullets the model produced mid-call survive past the meeting.
  copilot_ticks?: CoPilotTickResponse[];
  // The Co-Pilot board, with each question's after-call resolution.
  copilot_board?: CoPilotBoardItem[];
  // Audio integrity — same fields as on SessionSummary, see above.
  audio_integrity_warning?: string | null;
  audio_actual_duration_s?: number | null;
  audio_expected_duration_s?: number | null;
  processing_error?: string | null;
  sync_warning?: string | null;
  capture_warning?: string | null;
  // How long finalize (WAV merge + optional AEC) took, in seconds. Kept
  // separate from ended_at/duration so a slow post-process never reads
  // as missing audio. null = predates this field, or finalize hasn't
  // completed.
  finalize_duration_s?: number | null;
  // Offline AEC decision for this session's finalize, if the
  // echo-cancellation toggle was on. `requested: false` = toggle was
  // off. `accepted: null` means AEC was requested but no decision came
  // back (child crashed, or didn't report one) — this is DELIBERATELY
  // distinct from a rejection (`accepted: false` with a real `reason`)
  // and must be rendered as "unknown", never merged with either.
  aec_outcome?: {
    requested: boolean;
    accepted?: boolean | null;
    reason?: string | null;
    erle_db?: number | null;
    residual_delay_ms?: number | null;
  } | null;
  // Finalize-in-progress state, persisted so it survives a backend
  // restart (see backend/services/recovery_service.py's startup
  // sweep). Four states:
  //   null           — no finalize in flight right now (either none
  //                    has run yet, or the last one succeeded).
  //   "queued"       — this recording's finalize is waiting behind
  //                    ANOTHER finalize job that currently holds the
  //                    backend's single process-wide finalize slot
  //                    (2026-08 serialization — at most one finalize
  //                    subprocess runs at a time so it can never starve
  //                    a still-live recording of CPU). Treat the same
  //                    as "finalizing" for gating AI actions/playback;
  //                    the distinct value exists so the message can
  //                    honestly say "waiting behind another job"
  //                    instead of implying this one is already running.
  //   "finalizing"   — the post-stop finalize subprocess (WAV merge,
  //                    optional echo-cancellation pass, resample) is
  //                    currently running. `finalize_started_at` is set;
  //                    this is a normal, temporary state — AI actions
  //                    and playback should show "processing", not an
  //                    error, and the Process/Summarize/etc buttons
  //                    should be disabled rather than left clickable
  //                    (a user hitting Process mid-finalize is exactly
  //                    the field bug this field exists to fix).
  //   "failed"       — the finalize subprocess errored or crashed;
  //                    `finalize_error` holds the reason. Distinct from
  //                    a genuinely-missing file: this is a known,
  //                    explainable failure.
  finalize_status?: "finalizing" | "queued" | "failed" | null;
  // Whether echo cancellation is part of the finalize currently
  // running. `aec_outcome` cannot answer this — it only exists once
  // finalize has returned, which is exactly when the progress banner
  // stops being shown. Optional: false for anything written before the
  // field existed, which is the safe direction (a banner that
  // under-claims is cosmetic; one that over-claims is the bug).
  finalize_aec_requested?: boolean;
  finalize_started_at?: string | null;
  finalize_error?: string | null;
}

export interface Speaker {
  speaker_id: string;
  display_name: string;
  // Set when this session-local speaker is linked to a persistent
  // SpeakerProfile, either via auto-match after diarize or because the
  // user manually renamed them.
  profile_id?: string | null;
  // Cosine similarity (0-1) when this is an unconfirmed auto-match.
  // null after the user confirms or manually renames.
  match_confidence?: number | null;
  // True after the user has accepted the auto-match (or done a manual
  // rename, which counts as acceptance). Drives whether the UI shows
  // the "(87%) confirm?" badge.
  match_confirmed?: boolean;
}

export interface SpeakerProfile {
  profile_id: string;
  display_name: string;
  created_at: string;
  updated_at: string;
  confirmation_count: number;
  session_count: number;
  sessions_seen_in: string[];
}

export interface UnprocessedSession {
  session_id: string;
  display_name: string;
  started_at: string | null;
  duration_s: number;
  client: string;
  project: string;
}

export interface ProcessFullStages {
  transcribe_diarize?: string;
  summary?: string;
  action_items?: string;
  decisions?: string;
  requirements?: string;
  follow_up_drafts?: string;
}

// What a follow-up run produced. See `followUpDrafts` below — "draft"
// is a message in a mailbox, "compose_link" is a URL and nothing more.
export type FollowUpArtifact = "draft" | "compose_link";

// One recipient's prefilled Outlook Web compose window, not yet opened.
// The app deliberately does NOT open these itself: ten compose tabs
// firing at once is worse than the bug this replaced.
export interface ComposeLink {
  owner: string;
  display_name: string;
  // "" when the owner label could not be resolved to a mailbox. The
  // compose window still opens; the To: field is just empty.
  address: string;
  subject: string;
  // ALWAYS the full drafted text, even when `truncated` is true. This
  // is what the copy button hands over.
  body: string;
  url: string;
  // true when the body did not fit the URL length budget and the link
  // opens with a shortened version. The full text is still in `body`.
  truncated: boolean;
  addressed: boolean;
}

export const sessionsApi = {
  // AI extraction
  // Make (or remake) the "What I missed" brief for a processed meeting.
  makeCatchUp: (id: string) =>
    request<{ ok: boolean; catch_up: CatchUpBrief }>(
      `/sessions/${id}/catch-up`, { method: "POST" }),
  processSession: (id: string) =>
    request<{ ok: boolean; segments: number; speakers: number }>(
      `/sessions/${id}/process`, { method: "POST" }
    ),
  summarize: (id: string, template: string) =>
    request<{ ok: boolean; summary: string }>(
      `/sessions/${id}/summarize`,
      { method: "POST", body: JSON.stringify({ template }) }
    ),
  actionItems: (id: string) =>
    request<{ ok: boolean; action_items: string }>(
      `/sessions/${id}/action-items`, { method: "POST" }
    ),
  requirements: (id: string) =>
    request<{ ok: boolean; requirements: string }>(
      `/sessions/${id}/requirements`, { method: "POST" }
    ),
  decisions: (id: string) =>
    request<{ ok: boolean; decisions: string }>(
      `/sessions/${id}/decisions`, { method: "POST" }
    ),
  // One-shot pipeline — used by auto_process_after_stop. Runs transcribe,
  // diarize, summary, action items, decisions, requirements sequentially.
  // Each stage succeeds or fails independently; response.stages shows which.
  processFull: (
    id: string,
    opts: { template?: string; follow_up_drafts?: boolean } = {},
  ) =>
    request<{ ok: boolean; stages: ProcessFullStages }>(
      `/sessions/${id}/process_full`,
      {
        method: "POST",
        body: JSON.stringify({
          template: opts.template ?? "General",
          follow_up_drafts: opts.follow_up_drafts ?? false,
        }),
      },
    ),
  // `state` says WHY drafts_created is zero — "no_action_items",
  // "unreadable_format" (we had items but could not read an owner out of
  // any of them), "generic_owners_only", or "unsupported_platform".
  // Collapsing those into one "nobody was attributed" toast was the bug
  // this field exists to fix. `source` is "commitments" | "action_items".
  //
  // A NON-zero drafts_created is not automatically good news either, so
  // the run also reports what those drafts are and where they went:
  //   addressed / unaddressed — a draft whose recipient could not be
  //     resolved is still created (the body is useful, the user fills in
  //     the To: field) but it CANNOT be sent, and rendering it as
  //     finished is the same unreadable-vs-absent bug in a new place.
  //   unverified — items the mail client accepted but did not confirm
  //     persisting. Excluded from drafts_created on purpose.
  //   location / account — which folder and which mailbox they landed
  //     in. `mail.Save()` takes no folder, so this is read back after
  //     the fact rather than assumed; either can be "" when the read-back
  //     failed, and `message` then says so rather than naming a folder
  //     nobody checked.
  // `message` is the assembled sentence and is the string to show.
  //
  // `artifact` says WHAT drafts_created counts, and the two values are
  // not interchangeable:
  //   "draft"        — a message the mail client wrote into a mailbox.
  //                    It has a folder and an account; it is still there
  //                    tomorrow.
  //   "compose_link" — an Outlook Web compose URL. NOTHING was written
  //                    anywhere: close the tab without saving and it is
  //                    gone, and no Drafts folder ever held it. Produced
  //                    when calendar_source is "extension" (the user
  //                    cannot use a desktop mail client, which is why
  //                    they set it), on every platform. `location` and
  //                    `account` are always "" in this mode, and
  //                    `compose_links` carries one entry per recipient.
  // Never render the second as the first.
  followUpDrafts: (id: string, tone = "friendly-professional") =>
    request<{
      ok: boolean;
      drafts_created: number;
      state: string;
      source: string;
      message: string;
      owners: number;
      addressed: number;
      unaddressed: number;
      unverified: number;
      location: string;
      account: string;
      artifact: FollowUpArtifact;
      compose_links: ComposeLink[];
    }>(
      `/sessions/${id}/follow_up_drafts`,
      { method: "POST", body: JSON.stringify({ tone }) },
    ),
  // Sessions with audio on disk but no transcript — polled by the UI so
  // we can badge the sidebar and fire a Windows toast when the count rises.
  listUnprocessed: () =>
    request<UnprocessedSession[]>("/sessions/unprocessed"),
  getSessionFull: (id: string) =>
    request<SessionFull>(`/sessions/${id}`),
  patchSession: (id: string, patch: {
    display_name?: string;
    client?: string;
    project?: string;
    template?: string;
    notes?: string;
  }) =>
    request<{ ok: boolean }>(`/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  renameSpeaker: (
    session_id: string,
    speaker_id: string,
    display_name: string,
    save_profile: boolean = true,
  ) =>
    request<{
      ok: boolean;
      speaker: Speaker;
      // What the backend did with the cross-session profile store:
      //   "created" — new profile saved from this voice
      //   "linked"  — linked to an existing same-named profile
      //   "refined" — already-linked profile got refined
      //   "skipped" — couldn't fingerprint (see profile_skip_reason)
      profile_action: "created" | "linked" | "refined" | "skipped";
      profile_skip_reason: string | null;
    }>(
      `/sessions/${session_id}/speakers/${encodeURIComponent(speaker_id)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ display_name, save_profile }),
      }
    ),
  confirmSpeakerMatch: (
    session_id: string,
    speaker_id: string,
    profile_id: string,
  ) =>
    request<{ ok: boolean; speaker: Speaker }>(
      `/sessions/${session_id}/speakers/${encodeURIComponent(speaker_id)}/confirm`,
      {
        method: "POST",
        body: JSON.stringify({ profile_id }),
      }
    ),
  rejectSpeakerMatch: (session_id: string, speaker_id: string) =>
    request<{ ok: boolean; speaker: Speaker }>(
      `/sessions/${session_id}/speakers/${encodeURIComponent(speaker_id)}/reject`,
      { method: "POST" }
    ),
  // ── Merging one person the diarizer split in two ──────────────────
  //
  // pyannote hands out a second label for the same participant partway
  // through a meeting, and because naming is per-label the half that
  // matched a saved profile gets the name while the other half stays
  // SPEAKER_03. mergeSpeakers rewrites every affected segment, so the
  // transcript, the export and the next regeneration all agree.
  //
  // Not to be confused with mergeSpeakerProfiles below, which merges
  // entries in the GLOBAL known-speakers roster and does not touch any
  // session's transcript.

  speakerMergeSuggestions: (session_id: string) =>
    request<{
      suggestions: {
        into: string;
        absorb: string[];
        reason: string;
        similarity: number | null;
        names: string[];
      }[];
      // Speakers with under 1.5s of speech never get a voice
      // fingerprint, so no suggestion can be made about them either
      // way. Listed so an empty `suggestions` doesn't read as
      // "checked, all fine".
      unfingerprinted: string[];
    }>(`/sessions/${session_id}/speakers/merge-suggestions`),
  mergeSpeakers: (
    session_id: string,
    speaker_ids: string[],
    opts: { into?: string; display_name?: string } = {},
  ) =>
    request<{
      ok: boolean;
      merge: {
        into: string;
        absorbed: string[];
        segments_moved: number;
        display_name: string;
      };
      speaker: Speaker;
      speakers: Record<string, Speaker>;
    }>(`/sessions/${session_id}/speakers/merge`, {
      method: "POST",
      body: JSON.stringify({ speaker_ids, ...opts }),
    }),
  // ── Cross-session speaker profiles ────────────────────────────────
  listSpeakerProfiles: () => request<SpeakerProfile[]>("/speaker-profiles"),
  renameSpeakerProfile: (profile_id: string, display_name: string) =>
    request<SpeakerProfile>(
      `/speaker-profiles/${encodeURIComponent(profile_id)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ display_name }),
      }
    ),
  deleteSpeakerProfile: (profile_id: string) =>
    request<{ ok: boolean }>(
      `/speaker-profiles/${encodeURIComponent(profile_id)}`,
      { method: "DELETE" }
    ),
  mergeSpeakerProfiles: (profile_ids: string[], display_name: string) =>
    request<SpeakerProfile>("/speaker-profiles/merge", {
      method: "POST",
      body: JSON.stringify({ profile_ids, display_name }),
    }),
  bulkTag: (session_ids: string[], client?: string, project?: string) =>
    request<{ updated: number }>("/tags/apply", {
      method: "POST",
      body: JSON.stringify({ session_ids, client, project }),
    }),
  suggestTagging: (client: string, project = "") =>
    request<{ suggestions: Array<{
      session_id: string;
      display_name: string;
      started_at: string;
      confidence: number;
      reason: string;
    }> }>("/clients/suggest-tagging", {
      method: "POST",
      body: JSON.stringify({ client, project }),
    }),
  getSessionRaw: (id: string) =>
    request<Record<string, unknown>>(`/sessions/${id}`),
  // Sessions
  listSessions: () => request<SessionSummary[]>("/sessions"),
  deleteSession: (id: string) =>
    request<{ ok: boolean }>(`/sessions/${id}`, { method: "DELETE" }),
  // Audio or video, a Teams / Zoom transcript, or both (file_path is ""
  // for a transcript alone). A video's sound track is extracted on the
  // backend; with `process` the full pipeline then runs in the background.
  importSession: (body: {
    file_path: string;
    transcript_path?: string;
    display_name?: string;
    client?: string;
    project?: string;
    template?: string;
    process?: boolean;
  }) =>
    request<{
      ok: boolean;
      session_id: string;
      processing: boolean;
      // A video: its slides / shared screens are being pulled out in
      // the background and land in the meeting's Screenshots tab.
      slides?: boolean;
      duration_s: number | null;
      speakers?: string[];
      notes?: string[];
    }>("/sessions/import", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  exportSession: (id: string) =>
    request<{ ok: boolean; target_dir: string; paths: string[] }>(
      `/sessions/${id}/export`, { method: "POST" }
    ),
};
