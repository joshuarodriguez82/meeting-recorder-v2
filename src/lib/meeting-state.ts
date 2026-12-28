/** What state a meeting is in, and how the app says so. */

import { formatDuration, type SessionSummary } from "@/lib/api";

/** Shared by a row of the list and a meeting's details. */
export type MeetingState = Partial<Pick<SessionSummary,
  "finalize_status" | "finalize_started_at" | "finalize_error"
  | "finalize_aec_requested" | "capture_warning" | "audio_integrity_warning"
  | "audio_actual_duration_s" | "audio_expected_duration_s"
  | "processing_error" | "sync_warning">>;

export interface StateNote {
  type: "in-progress" | "error" | "warning" | "info";
  text: string;
}

/** Its audio is still being put together after the recording stopped. */
export function isFinalizing(s: MeetingState): boolean {
  return s.finalize_status === "finalizing" || s.finalize_status === "queued";
}

function since(startedAt: string | null | undefined, now: number): string {
  const started = Date.parse(startedAt ?? "");
  return Number.isNaN(started)
    ? "" : ` (${formatDuration(Math.max(0, Math.round((now - started) / 1000)))} so far)`;
}

/** How the saving of a recording is going, or null when it is done. */
export function finalizeNote(s: MeetingState, now: number): StateNote | null {
  const time = since(s.finalize_started_at, now);
  switch (s.finalize_status) {
    case "queued":
      return {
        type: "in-progress",
        text: `Waiting for another recording to be saved first${time}. Nothing is lost.`,
      };
    case "finalizing":
      return {
        type: "in-progress",
        // Echo cancellation is named only when it is running: a merge
        // takes seconds, and "several minutes" makes that look stuck.
        text: `Saving the audio${time}. ${s.finalize_aec_requested
          ? "Echo cancellation can take several minutes."
          : "This usually takes a few seconds."} Nothing is lost.`,
      };
    case "failed":
      return {
        type: "error",
        text: `The audio could not be saved${s.finalize_error ? `: ${s.finalize_error}` : "."}`,
      };
    default:
      return null;
  }
}

/** What went wrong with a meeting, the worst first. */
export function meetingProblems(s: MeetingState): StateNote[] {
  const notes: (StateNote | null | "" | undefined)[] = [
    // First: with one side missing, the transcript and summary are of
    // half a conversation.
    s.capture_warning && { type: "error", text: s.capture_warning },
    s.processing_error && {
      type: "error", text: `${s.processing_error} Open the meeting and choose Process to try again.`,
    },
    s.audio_integrity_warning && { type: "warning", text: s.audio_integrity_warning },
    s.sync_warning && { type: "info", text: s.sync_warning },
  ];
  return notes.filter((n): n is StateNote => !!n);
}

/** Less of the microphone than this is not worth a line in the list. */
const LEAST_LOST_S = 30;

/** Seconds of the microphone the sync check found missing. Worded in
 *  backend/services/recording_service.py. */
function micBehind(sync: string | null | undefined): number {
  return Number(/~(\d+)s behind real time/.exec(sync ?? "")?.[1] ?? 0);
}

const about = (seconds: number) =>
  (seconds < 90 ? `About ${Math.round(seconds)} seconds` : `About ${Math.round(seconds / 60)} min`);

/**
 * The same in a few words, for a list. Tracks that ran a little apart are
 * a measurement, not a problem: only the details say it.
 */
export function problemLabels(s: MeetingState): StateNote[] {
  const lost = (s.audio_expected_duration_s ?? 0) - (s.audio_actual_duration_s ?? 0);
  const behind = micBehind(s.sync_warning);
  const notes: (StateNote | null | "" | undefined | false)[] = [
    s.finalize_status === "failed" && { type: "error", text: "Audio not saved" },
    s.capture_warning && {
      type: "error",
      text: s.capture_warning.includes("for part of") ? "Other people partly missing" : "Other people not recorded",
    },
    s.processing_error && { type: "error", text: "Processing failed" },
    s.audio_integrity_warning && {
      type: "warning",
      text: s.audio_actual_duration_s && lost > 0 ? `${about(lost)} of audio missing` : "Some audio missing",
    },
    !s.audio_integrity_warning && behind >= LEAST_LOST_S && {
      type: "warning", text: `${about(behind)} of your microphone missing`,
    },
    s.sync_warning?.includes("system audio could not be written") && {
      type: "warning", text: "Some system audio missing",
    },
  ];
  return notes.filter((n): n is StateNote => !!n);
}

/** How long a meeting imported from elsewhere counts as new. */
const NEW_FOR_MS = 24 * 3600 * 1000;

export function justImported(s: Pick<SessionSummary, "imported_at">, now: number): boolean {
  return !!s.imported_at && now - Date.parse(s.imported_at) < NEW_FOR_MS;
}

/**
 * Where a meeting goes when sorted by date. One imported in the last day
 * counts as newer than any recording: it is dated by when it happened,
 * which can be days back, and would look as if it never arrived.
 */
export function dateRank(
  s: Pick<SessionSummary, "imported_at" | "started_at">, now: number,
): number {
  const at = justImported(s, now) ? now + Date.parse(s.imported_at ?? "") : Date.parse(s.started_at);
  return Number.isNaN(at) ? 0 : at;
}

/** Recorded, and nothing made from it yet. */
export function isWaiting(
  s: Pick<SessionSummary, "audio_exists" | "has_transcript" | "processing_now">,
): boolean {
  return s.audio_exists && !s.has_transcript && !s.processing_now;
}

const STAGES = [
  ["has_transcript", "transcript"],
  ["has_summary", "summary"],
  ["has_action_items", "actions"],
  ["has_decisions", "decisions"],
  ["has_requirements", "requirements"],
] as const;

export interface Progress {
  type: "success" | "in-progress" | "pending" | "error" | "stopped";
  text: string;
}

/**
 * How far a meeting got. One that stopped halfway has to show without
 * opening it: that is what a crash in the middle of processing leaves.
 */
export function meetingProgress(s: MeetingState & Pick<SessionSummary,
  "audio_exists" | "processing_now" | (typeof STAGES)[number][0]>): Progress {
  if (s.finalize_status === "failed") return { type: "error", text: "Audio not saved" };
  if (s.finalize_status === "queued") return { type: "in-progress", text: "Waiting to be saved" };
  if (s.finalize_status === "finalizing") return { type: "in-progress", text: "Saving the audio" };
  if (s.processing_now) return { type: "in-progress", text: "Processing" };
  const missing = STAGES.filter(([field]) => !s[field]).map(([, name]) => name);
  if (missing.length === STAGES.length) {
    return s.audio_exists
      ? { type: "pending", text: "Not processed" }
      : { type: "stopped", text: "No audio or transcript" };
  }
  if (missing.length) return { type: "pending", text: `No ${missing.join(", ")}` };
  return { type: "success", text: s.audio_exists ? "Ready" : "Ready, no audio file" };
}
