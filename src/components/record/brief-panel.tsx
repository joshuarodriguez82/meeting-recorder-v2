"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api, type Meeting, type SessionSummary } from "@/lib/api";
import { citedParts } from "@/lib/citations";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { shortDate } from "@/lib/short-date";
import { latestProject, suggestClient } from "@/lib/suggest-client";
import { counted } from "@/lib/table-prefs";
import { CopyButton } from "@/components/common/copy-button";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

type Brief = Awaited<ReturnType<typeof api.prepBriefFromMeeting>>;

/**
 * What to know before a meeting: from past ones with the same client, and
 * from that client's documents.
 *
 * A meeting it names opens. A document is only named, and looks
 * different: what a signed document says and what someone said on a call
 * are not worth the same.
 */
export function BriefPanel({ asked, sessions, recording, onClose, onOpenSession, onUse }: {
  /** A new object each time one is asked for. */
  asked: { meeting: Meeting };
  sessions: SessionSummary[];
  recording: boolean;
  onClose: () => void;
  onOpenSession: OpenMeeting;
  onUse: (m: Meeting, client: string, project: string) => void;
}) {
  const { meeting } = asked;
  // As it was when asked for: the list is read again in the background,
  // which must not write the brief anew.
  const [scope] = useState(() => {
    const client = suggestClient(meeting.attendees ?? [], sessions) ?? "";
    return { client, project: client ? latestProject(client, sessions) : "" };
  });
  const [brief, setBrief] = useState<Brief | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [context, setContext] = useState("");

  const turn = useRef(0);
  const write = async (extra: string) => {
    const mine = ++turn.current;
    // What the meeting is about. The brief is written without it too.
    const body = meeting.source === "extension" ? meeting.body || ""
      : await api.getMeetingDetail(meeting.subject, meeting.start).then((d) => d.body || "", () => "");
    try {
      const next = await api.prepBriefFromMeeting({
        subject: meeting.subject,
        attendees: meeting.attendees || [],
        scheduled_start_iso: meeting.start,
        scheduled_end_iso: meeting.end,
        ...scope,
        body,
        user_context: extra,
      });
      if (mine === turn.current) { setBrief(next); setError(null); }
    } catch (e) {
      if (mine === turn.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mine === turn.current) setBusy(false);
    }
  };
  const again = (extra: string) => { setBusy(true); void write(extra); };
  const first = useRef(write);
  useEffect(() => {
    const turns = turn;
    void first.current("");
    return () => { turns.current += 1; };
  }, []);

  const meetings = useMemo(
    () => new Map((brief?.referenced_sessions ?? []).map((s) => [s.session_id, s])), [brief]);
  const known = useMemo(() => new Set(meetings.keys()), [meetings]);
  const documents = brief?.referenced_documents ?? [];
  const inline = (text: string) => citedParts(text, known).map((p, i) => {
    if (p.kind === "text") return p.text;
    if (p.kind === "document") return <Badge key={i}>{p.name}</Badge>;
    const name = meetings.get(p.id)?.display_name || p.id;
    return (
      <Link key={i} href="#" onFollow={(e) => { e.preventDefault(); onOpenSession(p.id); }}>
        {name}
      </Link>
    );
  });

  return (
    <SidePanel title={`Brief: ${meeting.subject}`} request={asked} onClose={onClose}>
      <SpaceBetween size="l">
        <Box color="text-body-secondary">
          {shortDate(meeting.start)}, {meeting.duration} min
          {scope.client && `, ${[scope.client, scope.project].filter(Boolean).join(" / ")}`}
        </Box>
        {busy && <Status type="loading">Reading past meetings and writing the brief</Status>}
        {error && !busy && <Status type="error">The brief was not written: {error}</Status>}
        <SpaceBetween direction="horizontal" size="xs">
          <Button
            disabled={recording}
            disabledReason="A recording is in progress"
            onClick={() => onUse(meeting, scope.client, scope.project)}
          >
            Use for recording
          </Button>
          {error && !busy && <Button iconName="refresh" onClick={() => again(context)}>Try again</Button>}
          {brief && !busy && !error && <CopyButton text={brief.markdown} />}
        </SpaceBetween>
        {brief && !busy && !error && (
          <>
            <Prose markdown={brief.markdown} inline={inline} />
            <Box variant="small" display="block">
              From {counted(known.size, ["past meeting", "past meetings"])}
              {documents.length > 0
                && ` and ${counted(documents.length, ["document", "documents"])}`}
              {brief.last_meeting_at && `. The last meeting was on ${shortDate(brief.last_meeting_at)}`}.
            </Box>
            {documents.length > 0 && (
              <div>
                <Box variant="awsui-key-label">Documents used</Box>
                <ul className="plain-list">
                  {documents.map((d) => (
                    <li key={d.doc_path || d.doc_name} title={d.doc_path || undefined}>
                      {d.doc_name}, {counted(d.chunk_count, ["excerpt", "excerpts"])}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
        <FormField
          label="Anything to add?"
          description="What the invite and past meetings can't know. The brief is written again with it."
        >
          <SpaceBetween size="xs">
            <Textarea
              value={context}
              onChange={({ detail }) => setContext(detail.value)}
              rows={3}
              disabled={busy}
              ariaLabel="Anything to add?"
              placeholder="Their CFO joined and wants a 60-day plan."
            />
            <Button
              disabled={busy || !context.trim()}
              onClick={() => again(context)}
            >
              Write it again
            </Button>
          </SpaceBetween>
        </FormField>
      </SpaceBetween>
    </SidePanel>
  );
}
