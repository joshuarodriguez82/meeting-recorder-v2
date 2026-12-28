"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { api, type HubConnection, type HubProgress, type SessionSummary } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { hubFormChanged, reasonOf } from "@/lib/hub-form";
import { hubMeetingsToFix } from "@/lib/hub-meetings";
import { hubSending } from "@/lib/hub-progress";
import { HubMeetingsList } from "@/components/hub-meetings-list";
import { HubSendProgress } from "@/components/hub-send-progress";
import { toast } from "@/lib/notify";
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
 * the first time one of its meetings is sent. Decisions are part of the
 * meeting's record; no hub memory is made of them. Transcripts and audio never
 * leave the machine. Only a personal workspace is accepted: the backend
 * asks the hub for the workspace kind and refuses a shared one.
 *
 * The token is sent once, kept in the OS keychain by the backend, and
 * never shown again; leaving the field blank on a later save keeps it.
 *
 * The page's Save Settings button saves this card too (through
 * onRegisterSave): a card on the Settings page that ignored that button
 * left the fields looking saved when nothing was. A failure stays on
 * the card, not only in a toast that is gone in a few seconds.
 */
export function HubConnectionCard({
  onRegisterSave, sessions = [], clients = [], onOpenSession, onSessionsChanged,
}: {
  // Settings passes a setter; the card hands it a function that saves
  // pending changes and resolves to null (nothing to save), "ok", or
  // the reason it failed.
  onRegisterSave?: (fn: (() => Promise<string | null>) | null) => void;
  // Every meeting, to say which are not on the hub or not complete.
  sessions?: SessionSummary[];
  clients?: string[];
  onOpenSession?: OpenMeeting;
  onSessionsChanged?: () => void;
} = {}) {
  const [conn, setConn] = useState<HubConnection | null>(null);
  const [hubUrl, setHubUrl] = useState("");
  const [token, setToken] = useState("");
  const [workspaceId, setWorkspaceId] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "sync" | "disconnect">("");
  const [error, setError] = useState("");
  const [progress, setProgress] = useState<HubProgress | null>(null);

  const reload = useCallback(async () => {
    try {
      const c = await api.hubConnection();
      setConn(c);
      // Empty when disconnected: an address left standing counted as a
      // change, and every later Save Settings asked for a token.
      setHubUrl(c.connected ? c.hub_url || "" : "");
      setWorkspaceId(c.connected ? c.workspace_id || "" : "");
    } catch {
      setConn({ connected: false });
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  // Read once when the card opens, then every two seconds while meetings
  // are being sent. `sending` turning false ends it.
  const sending = hubSending(progress);
  useEffect(() => {
    let gone = false;
    const read = async () => {
      try {
        const p = await api.hubProgress();
        if (!gone) setProgress(p);
      } catch { /* the app's own notice says when the backend is away */ }
    };
    void read();
    if (!sending) return () => { gone = true; };
    const timer = setInterval(() => void read(), 2000);
    return () => { gone = true; clearInterval(timer); };
  }, [sending]);

  // A send that is through changes the count and the last result. Only
  // those are read again: the fields may hold something not saved yet.
  const finishedAt = progress?.finished_at;
  useEffect(() => {
    if (!finishedAt) return;
    let gone = false;
    api.hubConnection().then((c) => { if (!gone) setConn(c); }, () => {});
    return () => { gone = true; };
  }, [finishedAt]);

  const connected = !!conn?.connected;
  const tokenSaved = connected && !!conn?.token_present;
  const canSave = !!hubUrl.trim() && (!!token.trim() || tokenSaved);
  // Anything typed that the backend does not hold yet.
  const dirty = hubFormChanged({ hubUrl, token, workspaceId }, conn);

  // Resolves to "ok" or the reason it failed; never throws.
  const connect = async (): Promise<string> => {
    if (!hubUrl.trim()) return "Enter the hub address";
    if (!token.trim() && !tokenSaved) return "Enter your personal access token";
    setBusy("save");
    setError("");
    try {
      const res = await api.hubConnect({
        hub_url: hubUrl.trim(),
        token: token.trim(),
        workspace_id: workspaceId.trim(),
      });
      setConn(res.connection);
      setHubUrl(res.connection.hub_url || "");
      setWorkspaceId(res.connection.workspace_id || "");
      setToken("");
      return "ok";
    } catch (e) {
      const why = reasonOf(e);
      setError(why);
      return why;
    } finally {
      setBusy("");
    }
  };

  const save = async () => {
    const result = await connect();
    if (result === "ok") toast.success("Context Hub connected");
    else {
      setError(result);
      toast.error(connected
        ? `Context Hub changes not saved: ${result}`
        : `Context Hub not connected: ${result}`);
    }
  };

  // Save Settings saves this card when it has changes.
  const pending = useRef<() => Promise<string | null>>(async () => null);
  useEffect(() => {
    pending.current = async () => {
      // The card's own button is at it already, and shows the outcome.
      if (busy || !dirty) return null;
      const result = await connect();
      if (result !== "ok") setError(result);
      return result;
    };
  });
  useEffect(() => {
    onRegisterSave?.(() => pending.current());
    return () => onRegisterSave?.(null);
  }, [onRegisterSave]);

  const toFix = hubMeetingsToFix(sessions);

  const syncAll = async () => {
    const n = toFix.unnamed.length;
    if (n && !(await confirmDialog(
      `${n} meeting${n === 1 ? " has" : "s have"} speakers without a name. `
      + "The hub will show them as SPEAKER_03 and the like until you name "
      + "them; the record is corrected when you do. Send now?",
      { title: "Speakers without a name" },
    ))) return;
    setBusy("sync");
    try {
      const res = await api.hubSyncAll();
      const skipped = res.skipped_no_client
        ? ` ${res.skipped_no_client} without a client were left out.`
        : "";
      // As the run begins. From here on it is read every two seconds.
      setProgress({
        total: res.queued, sent: 0, failed: [], waiting: 0, finished_at: null });
      toast.success(
        res.queued
          ? `Sending ${res.queued} meeting${res.queued === 1 ? "" : "s"} in the background.${skipped}`
          : `No processed meetings with a client to send.${skipped}`,
      );
    } catch (e) {
      toast.error(reasonOf(e));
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
      setError("");
      await reload();
      toast.success("Context Hub disconnected");
    } catch (e) {
      toast.error(reasonOf(e));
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
          Sends each processed meeting&apos;s summary, open action items,
          decisions and the names of who was there (never their email
          addresses) to your personal hub workspace. Decisions are kept in the
          meeting&apos;s record, not saved as hub memories. Every client gets
          its own hub project, named after the client and created the first time one
          of its meetings is sent. Prep Brief and Live Co-Pilot read that
          project back. Transcripts and audio are never sent to the hub, and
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

        {connected && (
          <HubMeetingsList
            meetings={toFix}
            clients={clients}
            onOpenSession={onOpenSession}
            onChanged={onSessionsChanged}
          />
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
          <Button
            variant="outline"
            onClick={syncAll}
            disabled={!!busy || sending || !connected || !conn?.token_present || !!conn?.broken}
            title={connected ? undefined : "Connect first to send past meetings"}
          >
            {(busy === "sync" || sending) && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
            Send past meetings
          </Button>
          {connected && (
            <Button variant="ghost" onClick={disconnect} disabled={!!busy}>
              Disconnect
            </Button>
          )}
        </div>
        {connected && progress && (
          <HubSendProgress progress={progress} sessions={sessions} />
        )}
        {error ? (
          <p className="flex items-start gap-2 text-sm text-destructive" role="alert">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            {connected ? "Changes not saved" : "Not connected"}: {error}
          </p>
        ) : !connected ? (
          <p className="text-xs text-muted-foreground">
            Not connected yet. Click Connect (or Save Settings) to connect;
            Send past meetings becomes available once it is.
            {!!conn?.legacy_bindings && ` ${conn.legacy_bindings} client${
              conn.legacy_bindings === 1 ? " is" : "s are"} still connected
              one by one, as in version 2.90. Connecting here takes them over.`}
          </p>
        ) : dirty ? (
          <p className="text-xs text-muted-foreground">
            Unsaved changes. Click Save (or Save Settings) to apply them.
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}
