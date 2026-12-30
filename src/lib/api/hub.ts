import { request } from "./client";

// The one AI Context Hub connection set in Settings. Every client uses
// it; each client's meetings go to the hub project named after the
// client, created on its first pushed meeting. Never holds the token.
export interface HubConnection {
  connected: boolean;
  hub_url?: string;
  workspace_id?: string;
  workspace_name?: string;
  // Per machine: the bindings file roams with the recordings folder,
  // each machine's keychain does not.
  token_present?: boolean;
  enabled?: boolean;
  // The hub rejected the token (401/403). Pushes stop until reconnected.
  broken?: boolean;
  broken_reason?: string;
  last_push_at?: string | null;
  last_push_result?: string | null;
  pushed_count?: number;
  clients?: { client: string; project_id: string; project_name: string }[];
  // Per-client bindings from 2.90.0 still in use; saving a connection
  // folds them in.
  legacy_bindings?: number;
}

// How far "Send past meetings" has got since the app started. A meeting
// the hub has already counts as sent. `finished_at` is null while it runs.
export interface HubProgress {
  total: number;
  sent: number;
  failed: { session_id: string; reason: string }[];
  // Of those not sent: could not be reached, tried again shortly.
  waiting: number;
  finished_at: string | null;
}

export interface HubSyncResult {
  ok: boolean;
  skipped?: boolean;
  reason?: string;
  session_pushed?: boolean;
  tasks_created?: number;
}

export const hubApi = {
  // ── AI Context Hub (meeting outcomes push, project context pull) ──
  hubConnection: (): Promise<HubConnection> => request("/hub/connection"),
  // A blank token keeps the one already saved for the same hub address;
  // a blank workspace means the token owner's personal workspace.
  hubConnect: (body: { hub_url: string; token: string; workspace_id: string }):
    Promise<{ ok: boolean; connection: HubConnection }> =>
    request("/hub/connection", { method: "POST", body: JSON.stringify(body) }),
  hubDisconnect: (): Promise<{ ok: boolean; existed: boolean }> =>
    request("/hub/connection", { method: "DELETE" }),
  // Queue every processed meeting that has a client. The push sends only
  // what the hub lacks, so a repeat is harmless.
  hubSyncAll: (): Promise<{ ok: boolean; queued: number; skipped_no_client: number }> =>
    request("/hub/sync-all", { method: "POST" }),
  hubProgress: (): Promise<HubProgress> => request("/hub/progress"),
  hubSync: (body: { session_id: string; force?: boolean }): Promise<HubSyncResult> =>
    request("/hub/sync", { method: "POST", body: JSON.stringify(body) }),
};
