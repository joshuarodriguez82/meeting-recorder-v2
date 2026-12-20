"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type HubConnection } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";

/**
 * The one AI Context Hub connection: hub address, personal access token
 * and (optionally) workspace, set once for every client.
 *
 * Each processed meeting that has a client sends its summary, open action
 * items and decisions to the hub project named after that client, created
 * the first time one of its meetings is sent. Transcripts and audio never
 * leave the machine. Only a personal workspace is accepted: the backend
 * asks the hub for the workspace kind and refuses a shared one.
 *
 * The token is sent once, kept in the OS keychain by the backend, and
 * never shown again; leaving the field blank on a later save keeps it.
 */
export function HubConnectionCard() {
  const [conn, setConn] = useState<HubConnection | null>(null);
  const [hubUrl, setHubUrl] = useState("");
  const [token, setToken] = useState("");
  const [workspaceId, setWorkspaceId] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "sync" | "disconnect">("");

  const reload = useCallback(async () => {
    try {
      const c = await api.hubConnection();
      setConn(c);
      if (c.connected) {
        setHubUrl(c.hub_url || "");
        setWorkspaceId(c.workspace_id || "");
      }
    } catch {
      setConn({ connected: false });
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  const connected = !!conn?.connected;
  const tokenSaved = connected && !!conn?.token_present;
  const canSave = !!hubUrl.trim() && (!!token.trim() || tokenSaved);

  const save = async () => {
    setBusy("save");
    try {
      const res = await api.hubConnect({
        hub_url: hubUrl.trim(),
        token: token.trim(),
        workspace_id: workspaceId.trim(),
      });
      setConn(res.connection);
      setWorkspaceId(res.connection.workspace_id || "");
      setToken("");
      toast.success(
        `Connected to ${res.connection.workspace_name || res.connection.workspace_id}`,
      );
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  const syncAll = async () => {
    setBusy("sync");
    try {
      const res = await api.hubSyncAll();
      const skipped = res.skipped_no_client
        ? ` ${res.skipped_no_client} without a client were left out.`
        : "";
      toast.success(
        res.queued
          ? `Sending ${res.queued} meeting${res.queued === 1 ? "" : "s"} in the background.${skipped}`
          : `No processed meetings with a client to send.${skipped}`,
      );
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  const disconnect = async () => {
    if (!(await confirmDialog(
      "Stop sending meetings to the Context Hub? What was already sent stays on the hub.",
      { title: "Disconnect Context Hub" },
    ))) return;
    setBusy("disconnect");
    try {
      await api.hubDisconnect();
      setToken("");
      await reload();
      toast.success("Context Hub disconnected");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>AI Context Hub</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Sends each processed meeting&apos;s summary, open action items and
          decisions to your personal hub workspace. Every client gets its own
          hub project, named after the client and created the first time one
          of its meetings is sent. Prep Brief and Live Co-Pilot read that
          project back. Transcripts and audio never leave this computer, and
          meetings without a client are not sent.
        </p>

        {connected && (
          <div className="space-y-1 rounded-md border p-3 text-sm">
            {conn?.broken ? (
              <p className="flex items-center gap-2 text-destructive">
                <AlertTriangle className="h-4 w-4" />
                The hub rejected the access token. Enter a new one and save.
              </p>
            ) : !conn?.token_present ? (
              <p className="flex items-center gap-2 text-amber-600">
                <AlertTriangle className="h-4 w-4" />
                Connected on another computer. Enter the access token to send
                meetings from this one.
              </p>
            ) : (
              <p className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-green-600" />
                Connected to {conn?.workspace_name || "your workspace"} ({conn?.workspace_id})
              </p>
            )}
            <p className="text-muted-foreground">
              {conn?.pushed_count ?? 0} meeting{conn?.pushed_count === 1 ? "" : "s"} sent
              {conn?.last_push_at
                ? `, last on ${new Date(conn.last_push_at).toLocaleString()}`
                : ""}
              {conn?.last_push_result && !conn.last_push_result.startsWith("ok")
                ? `. Last result: ${conn.last_push_result}`
                : ""}
            </p>
            {!!conn?.clients?.length && (
              <ul className="text-muted-foreground">
                {conn.clients.map((c) => (
                  <li key={c.client}>
                    {c.project_name || c.client}: hub project {c.project_id}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        <div className="space-y-2">
          <Label htmlFor="hub-url">Hub address</Label>
          <Input
            id="hub-url"
            value={hubUrl}
            onChange={(e) => setHubUrl(e.target.value)}
            placeholder="https://hub.example.com"
            autoComplete="off"
          />
        </div>
        <div className="space-y-2">
          <Label htmlFor="hub-token">Personal access token</Label>
          <Input
            id="hub-token"
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder={tokenSaved
              ? "Saved on this computer. Enter a new one to replace it"
              : "From the hub: Connect AIs, Advanced: access tokens"}
            autoComplete="off"
          />
        </div>
        <div className="space-y-2">
          <Label htmlFor="hub-workspace">Workspace ID (optional)</Label>
          <Input
            id="hub-workspace"
            value={workspaceId}
            onChange={(e) => setWorkspaceId(e.target.value)}
            placeholder="Leave blank to use your personal workspace"
            autoComplete="off"
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <Button onClick={save} disabled={!canSave || !!busy}>
            {busy === "save" && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
            {connected ? "Save" : "Connect"}
          </Button>
          {connected && (
            <>
              <Button
                variant="outline"
                onClick={syncAll}
                disabled={!!busy || !conn?.token_present || !!conn?.broken}
              >
                {busy === "sync" && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
                Send past meetings
              </Button>
              <Button variant="ghost" onClick={disconnect} disabled={!!busy}>
                Disconnect
              </Button>
            </>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
