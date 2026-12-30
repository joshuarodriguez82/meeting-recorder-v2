import { request } from "./client";

// Session Archive: roaming-library status. Mirrors ClientExportStatus's
// shape (folder / folder_present / counts) since it's the same
// convergence pattern, one level simpler — one artifact (the session
// JSON) per session instead of five independently-earned ones.
// Per-file roaming status for client_configs.json / summary_templates.json
// (field report 2026-08-07: these lived alongside the recordings dir but
// were never part of the session-JSON archive copy, so a client that
// exists only in client_configs.json — no tagged meeting yet — plus its
// Designated/Knowledge Folder settings, plus custom summary templates,
// never made it to the second machine). Mirrors
// backend/services/shared_state_sync.py's status() dict shape exactly.
export interface SharedStateFileStatus {
  local_present: boolean;
  archive_present: boolean;
  local_mtime: number | null;
  archive_mtime: number | null;
  direction: "push" | "pull" | "in-sync" | "absent";
  reason: string | null;
  // client_configs.json only: per-machine folder paths (export_folder /
  // knowledge_folder) that the last reconcile sweep cleared because they
  // were structurally foreign to this platform (e.g. a Windows drive
  // letter roamed onto a Mac). Field report 2026-08-07. Absent/empty on
  // summary_templates.json, which carries no filesystem paths.
  sanitized_cleared?: { client: string; field: string; old_value: string }[];
}

export interface ArchiveStatus {
  folder: string;
  folder_present: boolean;
  sessions_in_archive: number;
  sessions_local: number;
  pending: number;
  // Keyed by filename ("client_configs.json", "summary_templates.json").
  shared_state?: Record<string, SharedStateFileStatus>;
}

// GET /sessions/diagnostics — mirrors SessionService.scan_report() plus
// the two fields the endpoint adds (primary_dir, visible_in_app).
// Field report 2026-08-10: a user with 74 session files on disk saw 24
// in the app, and the only way anyone found out why was a PowerShell
// script talked through over an evening — the backend had this exact
// answer the whole time and nothing in the UI surfaced it.
export interface SessionsDiagnosticsRoot {
  path: string;
  session_files: number;
  // True only for a root that failed mid-scan (see unreachable_roots
  // for the error text); healthy roots always carry `false`.
  unreachable: boolean;
}

export interface SessionsDiagnosticsSkip {
  path: string;
  reason: string;
}

export interface SessionsDiagnosticsUnreachableRoot {
  path: string;
  error: string;
}

export interface SessionsDiagnostics {
  roots: SessionsDiagnosticsRoot[];
  // Session-file candidates found across every root, before any were
  // skipped for being unreadable/un-hydrated/non-dict.
  total: number;
  skipped: number;
  // Files of a meeting that is in another folder too, and listed once.
  copies?: number;
  // Capped server-side at 50 entries — see scan_report()'s docstring.
  skipped_detail: SessionsDiagnosticsSkip[];
  unreachable_roots: SessionsDiagnosticsUnreachableRoot[];
  // The active RECORDINGS_DIR — the one root writes go to.
  primary_dir: string;
  // What list_sessions() actually returns right now (post-dedupe,
  // post-skip) — i.e. what the Sessions list shows the user.
  visible_in_app: number;
}

export const libraryApi = {
  // Session Archive: roaming-library status + "Sync now". Status is
  // polled after Settings loads and after every sync; sync is
  // idempotent — a fully archived library queues 0.
  getArchiveStatus: () => request<ArchiveStatus>("/sessions/archive-status"),
  syncArchive: () =>
    request<ArchiveStatus & { queued: number }>(
      "/sessions/archive/sync", { method: "POST" }),
  // Where the app is looking for sessions, how many files each root
  // holds, and what it had to skip — see SessionsDiagnostics.
  getSessionsDiagnostics: () =>
    request<SessionsDiagnostics>("/sessions/diagnostics"),
  // Retention
  getRetentionStats: () =>
    request<{ total_bytes: number; session_count: number; wav_count: number }>(
      "/retention/stats"
    ),
  runRetentionCleanup: (processed_days: number, unprocessed_days: number) =>
    request<{
      deleted_count: number;
      bytes_freed: number;
      processed_deleted: number;
      unprocessed_deleted: number;
      orphans_deleted: number;
    }>(
      `/retention/cleanup?processed_days=${processed_days}&unprocessed_days=${unprocessed_days}`,
      { method: "POST" }
    ),
  // Ghost sessions: session_*.json files with no audio on disk and nothing
  // in them. Accumulate when the backend crashes mid-recording or
  // mid-finalize — v2.11.1's JSON-first writes leave the stub behind, but
  // the WAV never landed. Backend auto-purges stubs older than 14 days at
  // startup; the UI cleanup button removes whatever's left.
  listGhostSessions: () =>
    request<{
      count: number;
      auto_purge_age_days: number;
      items: {
        session_id: string;
        display_name: string;
        json_path: string;
        json_mtime_iso: string;
        age_days: number;
        audio_path: string;
      }[];
    }>("/ghost-sessions"),
  deleteGhostSessions: (body: { session_ids?: string[]; min_age_days?: number }) =>
    request<{ deleted: string[]; errors: { session_id: string; error: string }[] }>(
      "/ghost-sessions",
      { method: "DELETE", body: JSON.stringify(body) }
    ),
};
