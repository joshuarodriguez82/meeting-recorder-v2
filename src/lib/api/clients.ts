import { request } from "./client";

export interface ClientExportStatus {
  client: string;
  folder: string;
  folder_present: boolean;
  total: number;
  exportable: number;
  mirrored: number;
  pending: { session_id: string; display_name: string; missing: string[] }[];
}

export interface DocumentSkip {
  file: string;
  reason: string;
  // true when the file was never going to be a text document (image,
  // diagram, audio/video, archive) — expected, not a defect. false for
  // a genuine failure: missing library, corrupt file, unsupported
  // extension, empty extraction. See services/document_service.py.
  expected: boolean;
}

export interface KnowledgeReindexReport {
  indexed: number;
  unchanged: number;
  skipped: DocumentSkip[];
  total_chunks: number;
  removed_stale: number;
}

export interface ClientKnowledgeStatus {
  client: string;
  knowledge_folder: string;
  folder_present: boolean;
  indexed_documents: number;
  total_chunks: number;
  // What is actually SITTING in the folder right now, which the index
  // count alone cannot tell you. Indexing runs when the folder is set
  // and never again, so documents added afterwards are invisible until
  // someone reindexes — and until v2.76 nothing said so, which is how
  // an install ran for months with every client reporting 0 documents
  // while the folders were full.
  files_indexable?: number;
  files_unsupported?: number;
  scan_capped?: boolean;
  unindexed_documents?: number;
}

export interface EngagementOccurrence {
  session_id: string;
  display_name: string;
  at: string;
}

export interface EngagementRecord {
  id: string;
  status: string;
  source: string;
  occurrences: EngagementOccurrence[];
  // record-type-specific fields (text/title/decided/owner/…)
  [k: string]: unknown;
}

// Per-engagement manual overlay — fields the user pins by hand that
// can't be auto-rolled from meeting data. Merged into the register
// response by the backend.
export interface EngagementOverlay {
  status: string;
  exec_sponsor: string;
  next_milestone: string;
  notes: string;
  updated_at: string;
}

export interface EngagementRegister {
  client: string;
  project: string;
  generated_at: string;
  session_count: number;
  // ISO timestamps of the first and most recent meeting that fed this
  // register. Empty string when no sessions exist yet.
  first_meeting_at: string;
  last_meeting_at: string;
  counts: {
    open_requirements: number;
    decisions: number;
    open_action_items: number;
    open_questions: number;
    // Co-Pilot questions / follow-ups not answered in any meeting yet.
    // Optional: an older backend doesn't send it.
    open_copilot_followups?: number;
    open_defects?: number;
    outstanding_commitments: number;
    total_commitments: number;
  };
  commitments: {
    outstanding: number;
    delivered: number;
    dismissed: number;
    total: number;
  };
  requirements: EngagementRecord[];
  decisions: EngagementRecord[];
  action_items: EngagementRecord[];
  open_questions: EngagementRecord[];
  // The Co-Pilot's questions and follow-ups across the engagement,
  // checked against each meeting's transcript. AI suggestions.
  copilot_followups?: EngagementRecord[];
  // From UAT and triage calls. Here the last meeting says how it stands.
  defects?: EngagementRecord[];
  // Manual overlay merged in by the backend. Always present (with
  // empty fields when nothing has been set yet) so the UI doesn't
  // have to null-check.
  overlay: EngagementOverlay;
}

export const clientsApi = {
  // Per-client configs (designated export folder, knowledge folder, etc.)
  getClientConfigs: () =>
    request<Record<string, {
      export_folder: string;
      knowledge_folder?: string;
      display_name?: string;
    }>>("/clients/config"),
  // Both fields are optional — the endpoint merges onto the existing
  // stored config, so the Designated Folder card and the Knowledge
  // Folder card can each PUT only the field they own without wiping
  // the other one out.
  setClientConfig: (name: string, cfg: { export_folder?: string; knowledge_folder?: string }) =>
    request<{
      ok: boolean; export_folder: string; knowledge_folder: string;
      // Setting a folder backfills everything already tagged to this
      // client, so the response reports what it queued.
      queued?: number; mirrored?: number; exportable?: number;
    }>(
      `/clients/config/${encodeURIComponent(name)}`,
      { method: "PUT", body: JSON.stringify(cfg) }
    ),
  // Designated-Folder mirror status: how many of this client's meetings
  // have their artifacts on disk in the folder, and which don't.
  /** Makes a client known. One that is there keeps its folders: an empty
   *  folder sent along would take away the one that is set. */
  addClient: (name: string) =>
    request<{ ok: boolean }>(`/clients/config/${encodeURIComponent(name)}`,
      { method: "PUT", body: "{}" }),
  getClientExportStatus: (name: string) =>
    request<ClientExportStatus>(
      `/clients/${encodeURIComponent(name)}/export-status`),
  // Idempotent "Sync now" — queues an export for anything missing.
  reconcileClientExports: (name: string) =>
    request<ClientExportStatus & { queued: number }>(
      `/clients/${encodeURIComponent(name)}/reconcile`, { method: "POST" }
    ),
  // Knowledge Folder: per-client document search + Q&A index.
  getClientKnowledge: (name: string) =>
    request<ClientKnowledgeStatus>(
      `/clients/${encodeURIComponent(name)}/knowledge`),
  // Rename a client, or MERGE it into an existing one. Moves the
  // session tags and the indexed documents too — renaming only the
  // config entry is what leaves meetings stranded on a misspelling.
  // Never deletes a recording.
  renameClient: (name: string, newName: string) =>
    request<{
      ok: boolean; merged: boolean; sessions_retagged: number;
      documents_rekeyed: number; noop: boolean;
    }>(`/clients/${encodeURIComponent(name)}/rename`,
       { method: "POST", body: JSON.stringify({ new_name: newName }) }),
  // Removes the client's configuration. `untagSessions` also clears the
  // tag from its meetings; either way the recordings are untouched.
  deleteClient: (name: string, untagSessions: boolean) =>
    request<{ ok: boolean; sessions_untagged: number; recordings_deleted: number }>(
      `/clients/${encodeURIComponent(name)}?untag_sessions=${untagSessions}`,
      { method: "DELETE" }),
  renameProject: (client: string, oldName: string, newName: string) =>
    request<{ ok: boolean; sessions_retagged: number }>(
      `/clients/${encodeURIComponent(client)}/projects/rename`,
      { method: "POST",
        body: JSON.stringify({ old_name: oldName, new_name: newName }) }),
  deleteProject: (client: string, project: string) =>
    request<{ ok: boolean; sessions_retagged: number; recordings_deleted: number }>(
      `/clients/${encodeURIComponent(client)}/projects/${encodeURIComponent(project)}`,
      { method: "DELETE" }),
  reindexClientKnowledge: (name: string) =>
    request<KnowledgeReindexReport>(
      `/clients/${encodeURIComponent(name)}/knowledge/reindex`,
      { method: "POST" }
    ),
  // Engagement register: structured records rolled up across every
  // session for a client (optionally one project), deduped.
  engagementRegister: (client: string, project = "") => {
    const q = new URLSearchParams();
    if (project) q.set("project", project);
    const qs = q.toString();
    return request<{ ok: boolean; register: EngagementRegister }>(
      `/engagements/${encodeURIComponent(client)}/register${qs ? `?${qs}` : ""}`,
    );
  },
  // Render the register to a stable, hand-editable .xlsx in the
  // client's export folder. Returns the path (or a dated conflict
  // copy + warning if the workbook was open/locked).
  engagementExport: (client: string, project = "") => {
    const q = new URLSearchParams();
    if (project) q.set("project", project);
    const qs = q.toString();
    return request<{ ok: boolean; path: string; warning: string | null }>(
      `/engagements/${encodeURIComponent(client)}/export${qs ? `?${qs}` : ""}`,
      { method: "POST" },
    );
  },
  // Manual engagement overlay — status, exec sponsor, next milestone,
  // free-form notes. Layered on top of the auto-rolled register.
  putEngagementOverlay: (
    client: string,
    overlay: { project?: string; status?: string; exec_sponsor?: string;
               next_milestone?: string; notes?: string },
  ) =>
    request<{ ok: boolean; overlay: EngagementOverlay }>(
      `/engagements/${encodeURIComponent(client)}/overlay`, {
        method: "PUT",
        body: JSON.stringify(overlay),
      }),
  engagementKnownStatuses: () =>
    request<{ statuses: string[] }>("/engagements/known-statuses"),
};
