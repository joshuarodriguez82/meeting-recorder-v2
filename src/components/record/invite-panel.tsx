"use client";

import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, openExternal, type Meeting } from "@/lib/api";
import { meetingKey, noInviteText } from "@/lib/upcoming";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

interface Invite {
  attendees?: string[];
  body: string;
  join_url: string | null;
}

const FEW = 6;

function People({ names }: { names: string[] | undefined }) {
  const [all, setAll] = useState(false);
  // Not known and nobody are different answers.
  if (!names) return <Box color="text-body-secondary">The list could not be read.</Box>;
  if (!names.length) return <Box color="text-body-secondary">None listed</Box>;
  return (
    <>
      <ul className="plain-list">
        {(all ? names : names.slice(0, FEW)).map((n, i) => <li key={i}>{n}</li>)}
      </ul>
      {names.length > FEW && (
        <Button variant="inline-link" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${names.length}`}
        </Button>
      )}
    </>
  );
}

/** What a calendar invite says. */
export function InvitePanel({ asked, actions, onClose }: {
  /** A new object each time one is asked for. */
  asked: { meeting: Meeting };
  actions: React.ReactNode;
  onClose: () => void;
}) {
  const m = asked.meeting;
  const key = meetingKey(m);
  const [reply, setReply] = useState<{ key: string; invite?: Invite; error?: string } | null>(null);
  // Only the calendar on this computer can be asked for more. A meeting
  // the extension saw in Outlook Web brings all it has with it.
  const own = m.source === "extension";
  const { subject, start } = m;
  useEffect(() => {
    if (own) return;
    let live = true;
    api.getMeetingDetail(subject, start)
      .then((invite) => { if (live) setReply({ key, invite }); })
      .catch((e) => {
        if (live) setReply({ key, error: e instanceof Error ? e.message : String(e) });
      });
    return () => { live = false; };
  }, [own, key, subject, start]);

  const answer = own
    ? { invite: { attendees: m.attendees ?? [], body: m.body || "", join_url: m.join_url || null } }
    : reply?.key === key ? reply : null;
  const invite: Invite | undefined = answer?.invite;
  const error = answer && "error" in answer ? answer.error : undefined;
  const at = new Date(m.start);
  return (
    <SidePanel title={m.subject || "Untitled"} request={asked} onClose={onClose}>
      <SpaceBetween size="l">
        <SpaceBetween size="xs">
          <Box>
            {at.toLocaleString([], {
              weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit",
            })}, {m.duration} min
          </Box>
          {m.location && <Box color="text-body-secondary">{m.location}</Box>}
          {own && (
            <Box variant="small">
              Seen by the Chrome extension in Outlook Web, not in the
              calendar on this computer.
            </Box>
          )}
        </SpaceBetween>
        {actions}
        {!answer && <Status type="loading">Reading the invite</Status>}
        {error && <Status type="error">The invite could not be read: {error}</Status>}
        {invite?.join_url && (
          <SpaceBetween size="xs">
            <Button iconName="external" onClick={() => void openExternal(invite.join_url!)}>
              Join meeting
            </Button>
            <a className="path" href={invite.join_url}>{invite.join_url}</a>
          </SpaceBetween>
        )}
        <div>
          <Box variant="awsui-key-label">Organizer</Box>
          {m.organizer || <Box color="text-body-secondary">Not listed</Box>}
        </div>
        {invite && (
          <div>
            <Box variant="awsui-key-label">
              Attendees{invite.attendees ? ` (${invite.attendees.length})` : ""}
            </Box>
            <People key={key} names={invite.attendees} />
          </div>
        )}
        {invite && (
          <div>
            <Box variant="awsui-key-label">Invite text</Box>
            {invite.body
              ? <div className="pre-wrap">{invite.body}</div>
              : <Box color="text-body-secondary">{noInviteText(m.detail_status)}</Box>}
          </div>
        )}
      </SpaceBetween>
    </SidePanel>
  );
}
