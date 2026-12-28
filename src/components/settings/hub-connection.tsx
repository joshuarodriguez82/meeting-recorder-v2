"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import ProgressBar from "@cloudscape-design/components/progress-bar";
import SpaceBetween from "@cloudscape-design/components/space-between";
import {
  api, type HubConnection as Connection, type HubProgress, type SessionSummary,
} from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { hubFormChanged, reasonOf } from "@/lib/hub-form";
import { hubMeetingsToFix } from "@/lib/hub-meetings";
import { describeHubProgress, hubSending } from "@/lib/hub-progress";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { counted } from "@/lib/table-prefs";
import { Alerted } from "@/components/common/alerted";
import { Status } from "@/components/common/status";
import { TextField } from "./fields";
import { HubMeetings } from "./hub-meetings";

const MEETINGS = ["meeting", "meetings"] as const;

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
export function HubConnection({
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
  const [conn, setConn] = useState<Connection | null>(null);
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
      + "them. Naming them corrects the record. Send now?",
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
    <Container
      header={(
        <Header
          variant="h2"
          description="Sends each processed meeting to your own hub workspace, under a project named after its client."
          actions={connected && (
            <SpaceBetween direction="horizontal" size="xs">
              <Button loading={busy === "disconnect"} disabled={!!busy} onClick={() => void disconnect()}>
                Disconnect
              </Button>
              <Button
                loading={busy === "sync" || sending}
                disabled={!!busy || !tokenSaved || !!conn?.broken}
                onClick={() => void syncAll()}
              >
                Send past meetings
              </Button>
            </SpaceBetween>
          )}
        >
          AI Context Hub
        </Header>
      )}
    >
      <SpaceBetween size="l">
        {connected && conn && <ConnectionState conn={conn} />}
        {connected && progress && <Progress progress={progress} sessions={sessions} />}
        {connected && (
          <HubMeetings
            meetings={toFix}
            clients={clients}
            onOpenSession={onOpenSession}
            onChanged={onSessionsChanged}
          />
        )}
        <TextField
          label="Hub address"
          value={hubUrl}
          onChange={setHubUrl}
          placeholder="https://hub.example.com"
        />
        <TextField
          label="Personal access token"
          constraint={tokenSaved
            ? "One is saved on this computer. Type a new one to replace it."
            : "In the hub: Connect AIs, then Advanced, then access tokens."}
          secret
          value={token}
          onChange={setToken}
          placeholder={tokenSaved ? "Saved" : undefined}
        />
        <TextField
          label="Workspace ID (optional)"
          constraint="Empty is your personal workspace."
          value={workspaceId}
          onChange={setWorkspaceId}
        />
        {error && (
          <Alerted header={`${connected ? "Changes not saved" : "Not connected"}: ${error}`} />
        )}
        <div className="inline-edit">
          <Button loading={busy === "save"} disabled={!canSave || !!busy} onClick={() => void save()}>
            {connected ? "Save" : "Connect"}
          </Button>
          {!error && !connected && (
            <Box variant="small">
              Not connected yet. Save settings connects it too. After that you can send past meetings.
              {!!conn?.legacy_bindings && ` ${counted(conn.legacy_bindings, ["client is", "clients are"])
              } still connected one by one, as in version 2.90. Connecting here takes them over.`}
            </Box>
          )}
          {!error && connected && dirty && <Box variant="small">Not saved yet.</Box>}
        </div>
        <ExpandableSection headerText="What is sent">
          <SpaceBetween size="xs">
            <Box>
              The summary, open action items, decisions and the names of who was there, never their
              email addresses. Decisions are part of the meeting&apos;s record, not hub memories.
            </Box>
            <Box>
              A client&apos;s project is made when its first meeting is sent. Prep Brief and the Live
              Co-Pilot read that project back.
            </Box>
            <Box>Transcripts and audio are never sent, nor are meetings without a client.</Box>
          </SpaceBetween>
        </ExpandableSection>
      </SpaceBetween>
    </Container>
  );
}

function ConnectionState({ conn }: { conn: Connection }) {
  const said = conn.last_push_result;
  return (
    <SpaceBetween size="xxs">
      {conn.broken ? (
        <Status type="error">The hub refused the access token. Enter a new one and save.</Status>
      ) : !conn.token_present ? (
        <Status type="warning">
          Connected on another computer. Enter the access token to send meetings from this one.
        </Status>
      ) : (
        <Status type="success">
          Connected to {conn.workspace_name || "your workspace"} ({conn.workspace_id})
        </Status>
      )}
      <Box color="text-body-secondary">
        {counted(conn.pushed_count ?? 0, MEETINGS)} sent
        {conn.last_push_at ? `, last on ${shortDate(conn.last_push_at)}` : ""}
        {said && !said.startsWith("ok") ? `. The last one: ${said}` : ""}
      </Box>
      {!!conn.clients?.length && (
        <ExpandableSection headerText={counted(conn.clients.length, ["client with a hub project", "clients with a hub project"])}>
          <ul className="plain-list">
            {conn.clients.map((c) => (
              <li key={c.client}>{c.project_name || c.client}: {c.project_id}</li>
            ))}
          </ul>
        </ExpandableSection>
      )}
    </SpaceBetween>
  );
}

/** How far "Send past meetings" has got, and what did not arrive. */
function Progress({ progress, sessions }: { progress: HubProgress; sessions: SessionSummary[] }) {
  const view = describeHubProgress(progress, sessions);
  if (!view) return null;
  return (
    <SpaceBetween size="xs">
      <ProgressBar
        value={view.percent}
        ariaLabel="Meetings sent to the Context Hub"
        additionalInfo={view.title}
      />
      {view.problems.map(({ reason, meetings }) => (
        <ExpandableSection
          key={reason}
          headerText={`${meetings.length} not sent or not complete: ${reason}`}
        >
          <ul className="plain-list">{meetings.map((name, i) => <li key={i}>{name}</li>)}</ul>
        </ExpandableSection>
      ))}
    </SpaceBetween>
  );
}
