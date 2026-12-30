import { request } from "./client";

// A single co-pilot mode (persona) or meeting-type (modifier). Shape
// mirrors TemplateEntry on the summary side so the UI editor pattern
// is reusable.
export interface CoPilotPromptEntry {
  name: string;
  prompt: string;
  is_default: boolean;
  default_prompt: string | null;
}

export interface CoPilotTickResponse {
  clarifying_questions: string[];
  risks: string[];
  follow_ups: string[];
  segment_count: number;
  generated_at: string;
  // Set when the model call failed (so the panel can explain the quiet
  // instead of looking like an empty meeting). "timeout" = model too
  // slow (often a local model under load), "unreachable" = can't connect
  // (e.g. Ollama not running), "error" = other. Absent on success.
  error?: CoPilotErrorCode | null;
  error_detail?: string | null;
  hot?: boolean;
  // The whole board after this tick (backend/core/copilot_board.py).
  board?: CoPilotBoardItem[];
}

// "no_output" = the model answered with nothing usable (empty or
// non-JSON) — the backend has always sent it; the type didn't say so.
export type CoPilotErrorCode = "timeout" | "unreachable" | "error" | "no_output";

export type CoPilotKind = "clarifying_questions" | "risks" | "follow_ups";

export type CoPilotStatus = "open" | "done" | "dismissed" | "saved";

// One suggestion on the Co-Pilot board: repeats merge into it, and the
// user's verdict (done / dismissed / saved) sticks.
export interface CoPilotBoardItem {
  id: string;
  kind: CoPilotKind;
  text: string;
  status: CoPilotStatus;
  first_seen: string;
  last_seen: string;
  times_suggested: number;
  // Brought in or re-raised by the latest tick.
  fresh: boolean;
  // Set after the call by checking the item against the full transcript
  // (backend/core/copilot_followups.py). Absent = not checked.
  resolution?: "answered" | "partly" | "open";
  answer?: string;
}

export interface CoPilotQA {
  question: string;
  answer: string;
  asked_at: string;
}

// GET /recording/copilot/state — everything the panel shows. The
// backend runs the ticks itself; the panel only reads this.
export interface CoPilotState {
  active: boolean;
  paused: boolean;
  board: CoPilotBoardItem[];
  last_tick_at: string | null;
  next_tick_in_s: number | null;
  wide_interval_s: number | null;
  segment_count: number;
  error: CoPilotErrorCode | null;
  error_detail: string | null;
  qa: CoPilotQA[];
}

export const copilotApi = {
  // Live Co-Pilot tick. Backend reads the last ~10 min of live transcript
  // segments and asks the LLM for three short bullet lists. 403 means
  // the user hasn't turned the feature on; 409 means no active recording.
  copilotTick: () =>
    request<CoPilotTickResponse>("/recording/copilot/tick", {
      method: "POST",
    }),
  // Pulls every persisted tick on the active session so the panel can
  // rehydrate after a reload — otherwise the bullets vanish until the
  // next 45s tick fires.
  copilotState: () =>
    request<CoPilotState>("/recording/copilot/state"),
  copilotSetItem: (id: string, status: CoPilotStatus) =>
    request<CoPilotBoardItem>(
      `/recording/copilot/items/${encodeURIComponent(id)}`, {
        method: "POST",
        body: JSON.stringify({ status }),
      }),
  copilotPause: (paused: boolean) =>
    request<{ paused: boolean }>("/recording/copilot/pause", {
      method: "POST",
      body: JSON.stringify({ paused }),
    }),
  copilotAsk: (question: string) =>
    request<CoPilotQA>("/recording/copilot/ask", {
      method: "POST",
      body: JSON.stringify({ question }),
    }),
  copilotHistory: () =>
    request<{ ticks: CoPilotTickResponse[] }>("/recording/copilot/history"),
  // Co-Pilot mode + meeting-type libraries. Editable persona/modifier
  // prompts the user picks from at recording time; same edit/reset/
  // delete semantics as the summary template library.
  getCopilotModes: () =>
    request<CoPilotPromptEntry[]>("/copilot/modes"),
  putCopilotMode: (name: string, prompt: string) =>
    request<CoPilotPromptEntry>(`/copilot/modes/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ prompt }),
    }),
  deleteCopilotMode: (name: string) =>
    request<{ ok: boolean }>(`/copilot/modes/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  resetCopilotMode: (name: string) =>
    request<CoPilotPromptEntry>(
      `/copilot/modes/${encodeURIComponent(name)}/reset`, { method: "POST" }),
  getCopilotMeetingTypes: () =>
    request<CoPilotPromptEntry[]>("/copilot/meeting-types"),
  putCopilotMeetingType: (name: string, prompt: string) =>
    request<CoPilotPromptEntry>(
      `/copilot/meeting-types/${encodeURIComponent(name)}`, {
        method: "PUT",
        body: JSON.stringify({ prompt }),
      }),
  deleteCopilotMeetingType: (name: string) =>
    request<{ ok: boolean }>(
      `/copilot/meeting-types/${encodeURIComponent(name)}`, {
        method: "DELETE",
      }),
  resetCopilotMeetingType: (name: string) =>
    request<CoPilotPromptEntry>(
      `/copilot/meeting-types/${encodeURIComponent(name)}/reset`, {
        method: "POST",
      }),
  // Lightweight setter — flips active mode and/or meeting type without
  // rebuilding RecordingService (the full POST /settings would orphan
  // active capture threads). Lets the panel change them mid-recording.
  setCopilotActive: (mode?: string, meetingType?: string) =>
    request<{ mode: string; meeting_type: string }>(
      "/settings/copilot-active", {
        method: "POST",
        body: JSON.stringify({ mode, meeting_type: meetingType }),
      }),
  // Promote a single co-pilot bullet to an artifact on the active
  // session. Idempotent on exact-text — repeated clicks don't duplicate.
  saveCopilotSuggestion: (
    kind: "follow_up" | "decision" | "note", text: string,
  ) =>
    request<{ ok: boolean; kind: string }>(
      "/recording/copilot/save", {
        method: "POST",
        body: JSON.stringify({ kind, text }),
      }),
  // Hot variant of copilotTick — narrower window, tighter prompt,
  // biased toward empty. Frontend can poll this every ~15s alongside
  // the wide tick for just-in-time coaching. Same response shape.
  copilotHotTick: () =>
    request<CoPilotTickResponse>("/recording/copilot/hot-tick", {
      method: "POST",
    }),
  // Lightweight setter for live_copilot_enabled only. Unlike the full
  // POST /settings, this endpoint works while a recording is in
  // progress so the user can flip the panel on/off from the Record bar.
  setLiveCopilotEnabled: (enabled: boolean) =>
    request<{ live_copilot_enabled: boolean }>("/settings/live-copilot", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
};
