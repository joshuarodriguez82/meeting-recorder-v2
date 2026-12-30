import { request } from "./client";

export interface Meeting {
  subject: string;
  start: string;
  end: string;
  location: string;
  organizer: string;
  attendees: string[];
  duration: number;
  // Which pipeline this meeting came from. "outlook" = the local
  // calendar (Outlook COM / EventKit) — authoritative, has attendees,
  // body and a resolvable join link. "extension" = scraped out of
  // Outlook Web by the Chrome extension; the only way a meeting the
  // local calendar can't see reaches this list at all. Optional
  // because /calendar/today and older backends don't set it.
  source?: "outlook" | "extension";
  // Join link the extension saw in Outlook Web. Local meetings resolve
  // theirs lazily via /calendar/meeting-detail instead.
  join_url?: string;
  // The invite body / agenda, for extension-sourced meetings only —
  // local ones fetch theirs through /calendar/meeting-detail on
  // expand. Optional: the calendar grid has never carried a
  // description, so this is empty for everything captured before
  // extension 1.7 began reading Outlook's own calendar responses.
  body?: string;
  // Why the capture's click pass did or didn't fetch this meeting's
  // detail: "opened" | "opened_empty" | "no_tile" | "budget" | "".
  // Lets the empty state name the cause instead of claiming "no
  // description" for every failure mode.
  detail_status?: string;
}

// A Knowledge-Folder document the prep brief drew on. One entry per
// document (not per retrieved chunk); `similarity` is the best-matching
// chunk's cosine score.
export interface ReferencedDocument {
  doc_name: string;
  doc_path: string;
  chunk_count: number;
  similarity: number;
}

export interface AutoPrepBrief {
  key: string;
  subject: string;
  start_iso: string;
  markdown: string;
  related_count?: number;
  // Distinct Knowledge-Folder documents the cached brief drew on.
  // Recorded so a cached entry is self-describing; the auto path
  // resolves no client today, so this is 0 there.
  document_count?: number;
  minutes_before?: number;
  generated_at?: string;
  notified?: boolean;
}

export const calendarApi = {
  prepBrief: (subject: string, client: string, project: string, userContext = "") =>
    request<{
      brief: string;
      related_count: number;
      // Knowledge-Folder documents the brief was allowed to draw on.
      // Empty when the client has no indexed folder — the brief then
      // reads exactly as it did before document retrieval existed.
      referenced_documents?: ReferencedDocument[];
      document_count?: number;
    }>("/prep-brief", {
      method: "POST",
      body: JSON.stringify({
        subject, client, project, user_context: userContext,
      }),
    }),
  // Calendar-tile-driven prep brief: richer prompt + structured response
  // with referenced session metadata for click-to-jump rendering.
  prepBriefFromMeeting: (body: {
    subject: string;
    attendees: string[];
    scheduled_start_iso: string;
    scheduled_end_iso?: string;
    client: string;
    project: string;
    body?: string;
    user_context?: string;
  }) =>
    request<{
      markdown: string;
      referenced_sessions: Array<{
        session_id: string;
        display_name: string;
        started_at: string | null;
      }>;
      // Document equivalent of referenced_sessions. Claude cites these
      // inline as `[DOC: <doc_name>]`, which the modal renders as a
      // document chip — visibly distinct from a session citation, so
      // "the SOW says the cutover is in October" can't be mistaken for
      // "they said on the last call the cutover is in October".
      // Optional so an older backend (no field) still type-checks.
      referenced_documents?: ReferencedDocument[];
      related_count: number;
      document_count?: number;
      identified_client: string;
      identified_project: string;
      last_meeting_at: string | null;
    }>("/prep-brief/from-meeting", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Calendar
  getCalendarToday: () => request<Meeting[]>("/calendar/today"),
  getUpcomingMeetings: (hours: number = 168, refresh = false) =>
    request<Meeting[]>(
      `/calendar/upcoming?hours=${hours}${refresh ? "&refresh=true" : ""}`
    ),
  // Lazy per-meeting detail (agenda/body, attendees, parsed join link).
  // Fetched only when the user opens a meeting so the bulk list stays
  // fast — see the backend endpoint comment.
  getMeetingDetail: (subject: string, start: string) =>
    request<{ attendees: string[]; body: string; join_url: string | null }>(
      `/calendar/meeting-detail?subject=${encodeURIComponent(subject)}`
      + `&start=${encodeURIComponent(start)}`
    ),
  // Populated in EVERY mode since v2.73: `auto` merges the local
  // calendar and the extension, so the panel needs the extension's
  // counts to explain what it is showing there too. Availability used
  // to be decided by the local source alone even in `auto`, which is
  // why the same account reported "Connected" on macOS and "Not
  // connected" on Windows — see calendar_feed.calendar_availability.
  isCalendarAvailable: () =>
    request<{
      available: boolean;
      source?: string;
      // "local", "extension", or both. Empty when nothing answered.
      sources_answering?: string[];
      local_available?: boolean;
      // Why it ISN'T working, phrased for this platform. Always
      // present; empty string when the calendar is available, so the
      // UI can render it without branching on existence.
      reason?: string;
      last_capture_at?: string | null;
      event_count?: number;
      future_event_count?: number;
      // Which calendar-parse path produced the currently-retained
      // extension events, and why a fallback happened — see
      // backend/services/extension_calendar_service.py's
      // replace_all `import_meta` / capture_status.
      last_import_path?: string | null;
      last_import_raw?: number | null;
      last_import_kept?: number | null;
      last_import_dropped?: number | null;
      last_import_fallback_reason?: string | null;
      last_import_at?: string | null;
    }>("/calendar/available"),
  // Chrome extension bundling (see components/settings/chrome-extension.tsx).
  // `status` is one of "up_to_date" | "update_available" | "unknown_version"
  // | "never_posted" | "unknown" (bundled_version itself unavailable — a
  // dev build with no zip-bundle run) — see backend/services/
  // extension_bundle_service.py's extension_version_status for the exact
  // rules.
  // The last capture's own counters — how many panes were opened, how
  // many join-shaped URLs were found in them, and where they came
  // from. Previously reachable only inside a diagnostics zip.
  getCaptureDiagnostics: () =>
    request<{ available: boolean; diag: Record<string, unknown> }>(
      "/calendar/capture-diagnostics"),
  getExtensionInfo: () =>
    request<{
      bundled_version: string | null;
      last_seen_version: string | null;
      last_seen_at: string | null;
      status: "up_to_date" | "update_available" | "unknown_version" | "never_posted" | "unknown";
      install_path: string;
    }>("/extension/info"),
  // Writes/refreshes the bundled extension into its STABLE install
  // folder (same path every release — see backend endpoint docstring).
  installExtensionFiles: () =>
    request<{ ok: boolean; path: string; files: string[]; file_count: number }>(
      "/extension/install",
      { method: "POST" }
    ),
  // Auto pre-meeting briefs — generated backend-side before meetings.
  getAutoPrepBriefs: () => request<AutoPrepBrief[]>("/prep-brief/auto"),
  getPendingAutoPrepBriefs: () =>
    request<AutoPrepBrief[]>("/prep-brief/auto/pending"),
  markAutoPrepBriefNotified: (key: string) =>
    request<{ ok: boolean }>(
      `/prep-brief/auto/${encodeURIComponent(key)}/notified`,
      { method: "POST" }),
};
