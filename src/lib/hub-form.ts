import { ApiError, type HubConnection } from "./api";

/** Why a request failed, in the backend's words, without the status and
 *  the JSON or the title they arrive in. */
export function reasonOf(e: unknown): string {
  if (e instanceof ApiError && e.problem?.detail) return e.problem.detail;
  const msg = e instanceof Error ? e.message : String(e);
  const m = msg.match(/^\d{3}: (\{[\s\S]*\})$/);
  if (m) {
    try {
      const detail = (JSON.parse(m[1]) as { detail?: unknown }).detail;
      if (typeof detail === "string" && detail) return detail;
    } catch { /* not JSON: show it as it came */ }
  }
  return msg;
}

export interface HubForm {
  hubUrl: string;
  token: string;
  workspaceId: string;
}

/** Whether the form holds something the backend does not have yet. */
export function hubFormChanged(form: HubForm, conn: HubConnection | null): boolean {
  const saved = conn?.connected ? conn : null;
  const address = (url: string) =>
    url.trim().replace(/\/+$/, "").replace(/\/mcp$/, "");
  return !!form.token.trim()
    || address(form.hubUrl) !== address(saved?.hub_url || "")
    || form.workspaceId.trim() !== (saved?.workspace_id || "");
}
