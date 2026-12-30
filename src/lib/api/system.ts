import { authQuery, getBaseUrl, request } from "./client";

// Whether this machine can launch the MCP server, and with exactly
// which two strings. See backend/services/mcp_bundle_service.py.
export interface McpStatus {
  // Does this build carry mcp-server/? False in a dev checkout that
  // was never run through zip-bundle.py.
  bundled: boolean;
  // Is the `mcp` SDK importable by the app's venv Python? Installed on
  // demand, never at first launch — a resolution failure during the
  // bootstrap install bricks the app before it starts.
  installed: boolean;
  ready: boolean;
  mcp_dir: string | null;
  // Absolute path to run_mcp_server.py, or null when not bundled.
  launcher: string | null;
  // The app's venv Python — the one interpreter guaranteed to have both
  // the SDK and its dependencies.
  python: string;
  // When an AI assistant last called the backend, or null if none has
  // since the app started. This is the app answering "did my restart
  // take?" with a fact instead of the user guessing — the question that
  // cost one user an evening.
  last_client_seen_at?: string | null;
}

// Whether one AI tool is set up, and where its config lives.
export interface McpClientState {
  client: string;
  // False for tools we deliberately don't write for — Claude Code owns
  // its own config file and has a CLI for this; VS Code's location
  // depends on which extension is installed. Both keep the snippet.
  writable: boolean;
  path: string | null;
  // "manual" | "absent" | "current" | "stale" | "unreadable".
  // `stale` is configured-but-pointing-at-moved-paths, which produces a
  // client that lists the server and fails every call.
  state: string;
}

export interface DiagnosticCheck {
  id: string;
  label: string;
  status: "ok" | "warn" | "error" | "info";
  detail: string;
}

export interface Diagnostics {
  checks: DiagnosticCheck[];
  log_tail: string;
  // Last ~100 lines of crash.log — the faulthandler dump the backend
  // writes when it dies from a NATIVE fault (Windows 0xC0000005 /
  // 3221225477). Empty string on a healthy machine, and empty on older
  // backends that predate the field, hence optional. This is the only
  // artifact that survives an access violation; backend.log just stops
  // mid-line (field report 2026-08-11).
  crash_tail?: string;
  // ISO timestamp of the most recent crash recorded in crash.log, or
  // null when there's no crash (or none the backend could date). Shown
  // in the UI regardless of recency so the user can see how old it is.
  last_crash_at?: string | null;
  // crash.log is append-only and never deleted, so its existence alone
  // says nothing about whether the crash it documents still matters —
  // this is the recency check (backend threshold, currently 7 days)
  // that decides whether the "backend crashed" banner shows at all.
  crash_is_recent?: boolean;
}

/**
 * What a diagnostics export contains — shown to the user BEFORE they
 * click, and again afterwards with the real archive's contents.
 *
 * `members` is the file list; `descriptions` explains each one in plain
 * English; `excluded` is the explicit list of things the zip never
 * carries (transcripts, audio, meeting titles, attendee names, API
 * keys, file paths). Backend source of truth:
 * backend/utils/diagnostics_bundle.py.
 */
export interface DiagnosticsExportPreview {
  members: string[];
  descriptions: Record<string, string>;
  excluded: string[];
}

export interface DiagnosticsExport extends DiagnosticsExportPreview {
  path: string;
  filename: string;
  bytes: number;
}

export const systemApi = {
  // Resolve the cached backend base URL. Exposed for non-`request`
  // callers that need the URL directly — most notably the live
  // transcript SSE EventSource, which can't go through `request`.
  getBaseUrl,
  // Auth-token suffix for header-less consumers (EventSource, <audio>/
  // <img> src). Pass hasQuery=true when the path already contains `?`.
  authQuery,
  health: () => request<{ status: string; version: string }>("/health"),
  // GPU acceleration
  getGpuStatus: () => request<{
    current: string;
    detected: {
      nvidia: boolean; amd: boolean; intel: boolean;
      gpus: string[]; recommended: string;
      // Set on macOS by the backend so the frontend can swap the CUDA
      // card for an MPS card. Absent on Windows / Linux.
      platform?: string;
      apple_silicon?: boolean;
    };
    task: {
      running: boolean; phase: string; message: string;
      progress_lines: string[];
    };
    python_exe: string;
  }>("/gpu/status"),
  installGpuBackend: (backend: "cpu" | "cuda" | "directml") =>
    request<{ ok: boolean; backend: string }>("/gpu/install", {
      method: "POST",
      body: JSON.stringify({ backend }),
    }),
  // AI assistant access (MCP). `bundled` and `installed` are separate
  // because they fail for different reasons: "this build carries no
  // mcp-server/" is not something a user can click their way out of,
  // "the SDK isn't installed yet" is one button. `python` + `launcher`
  // are the two absolute paths an MCP client config needs — resolved
  // here so the user never has to know where their install lives.
  getMcpStatus: () => request<McpStatus>("/integrations/mcp/status"),
  // Per-client setup state. Each AI tool keeps its own config in its
  // own file; v2.72's card implied otherwise and a user who ran the
  // Claude Code command found Claude Desktop still blind.
  getMcpClients: () =>
    request<{ ready: boolean; clients: McpClientState[] }>(
      "/integrations/mcp/clients"
    ),
  // Writes our entry into one client's config — merges, backs up, and
  // refuses on a config it can't parse rather than clobbering it.
  setUpMcpClient: (clientId: string) =>
    request<{
      ok: boolean; client: string; path: string | null;
      backup?: string | null; created?: boolean; error?: string;
    }>(`/integrations/mcp/clients/${encodeURIComponent(clientId)}`,
       { method: "POST" }),
  // Installs the MCP SDK into the app's own venv. Reports pip's own
  // output on failure; the reason lives in those lines and nowhere else.
  installMcpSdk: () =>
    request<{ ok: boolean; output: string; status: McpStatus }>(
      "/integrations/mcp/install",
      { method: "POST" }
    ),
  // Filesystem helpers
  openFolder: (body: { kind: "recordings" | "client" | "path"; client?: string; path?: string }) =>
    request<{ ok: boolean; path: string }>("/system/open-folder", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  // Diagnostics — system health checks + a backend.log tail. Powers
  // Settings → Diagnostics so failures (Ollama down, dir not writable,
  // no mic) are visible without reading logs by hand.
  getDiagnostics: () => request<Diagnostics>("/diagnostics"),
  // What an "Export diagnostics" zip WOULD contain, without writing
  // one. Rendered before the user clicks so nobody finds out what they
  // shared only after sharing it.
  getDiagnosticsExportPreview: () =>
    request<DiagnosticsExportPreview>("/diagnostics/export/preview"),
  // Writes the support zip and reports exactly what went into it. The
  // member list comes back read from the finished archive, not from
  // the plan that built it, so what's shown is what's in the file.
  exportDiagnostics: () =>
    request<DiagnosticsExport>("/diagnostics/export", { method: "POST" }),
};
