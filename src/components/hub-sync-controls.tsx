"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type HubBinding } from "@/lib/api";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Loader2 } from "lucide-react";

/**
 * Connect a client (or one of its projects) to an AI Context Hub project.
 *
 * Once connected, every processed meeting of that client/project sends its
 * summary, open action items and decisions to the hub project, and Prep
 * Brief and Live Co-Pilot read that project's context. The transcript is
 * never sent. Only personal hub workspaces are accepted: the backend asks
 * the hub for the workspace kind and refuses a shared one.
 *
 * The personal access token is sent once, kept in the OS keychain by the
 * backend, and never shown again. A connection whose token the hub
 * rejected is marked broken and stops pushing until it is re-connected.
 */
export function HubSyncControls({ client, project }: {
  client: string;
  // "" connects the whole client; a project connects just that project.
  project: string;
}) {
  const [binding, setBinding] = useState<HubBinding | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [paste, setPaste] = useState(false);
  const [connection, setConnection] = useState("");
  const [hubUrl, setHubUrl] = useState("");
  const [workspaceId, setWorkspaceId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [token, setToken] = useState("");

  const scopeLabel = project ? `project "${project}"` : `client "${client}"`;

  const pasted = (() => {
    const t = connection.trim().replace(/^```[a-zA-Z]*\s*|\s*```$/g, "");
    if (!t) return null;
    try {
      const b = JSON.parse(t) as Record<string, unknown>;
      const ok = b && typeof b === "object"
        && (b.hubUrl || b.hub_url) && (b.workspaceId || b.workspace_id)
        && (b.projectId || b.project_id) && b.token;
      return ok ? { project: String(b.projectId ?? b.project_id ?? "") } : null;
    } catch { return null; }
  })();

  const reload = useCallback(async () => {
    try {
      const all = await api.hubBindings();
      const hit = Object.values(all).find(
        (b) => b.client === client.toLowerCase()
          && (b.project || "") === project.toLowerCase());
      setBinding(hit ?? null);
      if (hit) {
        setHubUrl(hit.hubUrl || "");
        setWorkspaceId(hit.workspaceId || "");
        setProjectId(hit.projectId || "");
      }
    } catch {
      setBinding(null);
    }
  }, [client, project]);

  useEffect(() => { void reload(); }, [reload]);

  const connect = async () => {
    setBusy(true);
    try {
      await api.hubBind(
        paste && connection.trim()
          ? { client, project, connection: connection.trim() }
          : {
              client, project, hub_url: hubUrl.trim(),
              workspace_id: workspaceId.trim(), project_id: projectId.trim(),
              token: token.trim(),
            });
      // The token now lives in the OS keychain and nowhere on this page.
      setConnection("");
      setToken("");
      setOpen(false);
      toast.success(`Connected ${scopeLabel} to Context Hub`);
      await reload();
    } catch (e) {
      toast.error(`Connect failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };

  const sendPast = async () => {
    setBusy(true);
    try {
      const r = await api.hubSyncScope({ client, project });
      toast.success(
        r.queued === 0
          ? "No processed meetings to send yet"
          : `Sending ${r.queued} meeting${r.queued === 1 ? "" : "s"} to Context Hub. `
            + "Anything already there is skipped.");
      setTimeout(() => void reload(), 4000);
    } catch (e) {
      toast.error(`${e instanceof Error ? e.message : e}`);
      await reload();
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    try {
      await api.hubUnbind({ client, project });
      setOpen(false);
      toast.success(`Disconnected ${scopeLabel} from Context Hub`);
      await reload();
    } finally {
      setBusy(false);
    }
  };

  const canConnect = paste
    ? !!pasted
    : !!(hubUrl.trim() && workspaceId.trim() && projectId.trim() && token.trim());

  return (
    <div className="relative flex items-center gap-2">
      {binding && !binding.broken && binding.token_present === false && (
        <span
          className="text-xs text-amber-700 dark:text-amber-400 max-w-[18rem] truncate"
          title="This connection travels with your recordings folder, but this computer's keychain has no hub token yet. Open Context Hub… and enter the token once on this computer."
        >
          Hub token needed on this device
        </span>
      )}
      {binding?.broken && (
        <span
          className="text-xs text-red-600 dark:text-red-400 max-w-[16rem] truncate"
          title={binding.broken_reason || "Context Hub rejected the token."}
        >
          Hub connection broken: reconnect
        </span>
      )}
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
        {binding ? "Context Hub…" : "Connect Context Hub…"}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Context Hub for {scopeLabel}</DialogTitle>
            <DialogDescription>
              {binding
                ? `Connected to hub project ${binding.projectId}`
                  + (binding.projectName ? ` (${binding.projectName})` : "")
                  + ` in workspace ${binding.workspaceName || binding.workspaceId}.`
                : "After each meeting is processed, its summary, open action items and "
                  + "decisions go to this hub project, and Prep Brief and Co-Pilot read the "
                  + "project's context. The transcript never leaves this computer. "
                  + "Personal hub workspaces only."}
            </DialogDescription>
          </DialogHeader>

          {binding && (
            <div className="text-xs text-muted-foreground space-y-1">
              <div>Meetings sent: {binding.pushed_count ?? 0}</div>
              {binding.last_push_at && (
                <div>
                  Last push: {new Date(binding.last_push_at).toLocaleString()}
                  {binding.last_push_result ? `: ${binding.last_push_result}` : ""}
                </div>
              )}
              {binding.broken && (
                <div className="text-red-600 dark:text-red-400">
                  {binding.broken_reason || "The hub rejected the token."} Enter a new token below.
                </div>
              )}
            </div>
          )}

          <div className="space-y-3">
            {!paste && (
              <>
                <Input placeholder="Hub address, e.g. https://hub.example.com"
                       value={hubUrl} onChange={(e) => setHubUrl(e.target.value)} />
                <Input placeholder="Workspace ID (your personal workspace)"
                       value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)} />
                <Input placeholder="Hub project ID, e.g. P-10"
                       value={projectId} onChange={(e) => setProjectId(e.target.value)} />
                <Input placeholder="Personal access token"
                       type="password" autoComplete="off"
                       value={token} onChange={(e) => setToken(e.target.value)} />
                <div className="text-xs text-muted-foreground">
                  Create a personal access token in the hub&apos;s settings. It is stored in
                  this computer&apos;s keychain and never shown again.
                </div>
              </>
            )}
            {paste && (
              <>
                <Textarea
                  className="h-40 font-mono text-xs"
                  autoFocus
                  spellCheck={false}
                  placeholder={'{\n  "hubUrl": "https://…",\n  "workspaceId": "…",\n  "projectId": "P-…",\n  "token": "…"\n}'}
                  value={connection}
                  onChange={(e) => setConnection(e.target.value)}
                />
                {connection.trim() && (
                  <div className={"text-xs " + (pasted ? "text-muted-foreground" : "text-red-600 dark:text-red-400")}>
                    {pasted
                      ? `Ready to connect${pasted.project ? ` to ${pasted.project}` : ""}`
                      : "Needs hubUrl, workspaceId, projectId and token."}
                  </div>
                )}
              </>
            )}
          </div>

          <DialogFooter className="sm:justify-between items-center gap-2">
            <button
              type="button"
              className="text-xs text-muted-foreground underline underline-offset-2"
              onClick={() => setPaste((v) => !v)}
            >
              {paste ? "Enter fields instead" : "Paste a connection block instead"}
            </button>
            <div className="flex flex-wrap gap-2 justify-end">
              {binding && (
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => void disconnect()}>
                  Disconnect
                </Button>
              )}
              {binding && !binding.broken && binding.token_present !== false && (
                <Button size="sm" variant="outline" disabled={busy} onClick={() => void sendPast()}>
                  Send past meetings
                </Button>
              )}
              <Button size="sm" disabled={busy || !canConnect} onClick={() => void connect()}>
                {busy ? <Loader2 className="h-4 w-4 mr-1 animate-spin" /> : null}
                {binding ? "Reconnect" : "Connect"}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
