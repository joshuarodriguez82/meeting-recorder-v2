"use client";

import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Tabs, { type TabsProps } from "@cloudscape-design/components/tabs";
import { formatDuration, type SessionFull } from "@/lib/api";
import { countUnnamed } from "@/lib/hub-meetings";
import { MEETING_TABS, type MeetingTab } from "@/lib/meeting-tabs";
import { countPeople } from "@/lib/speakers";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";
import { CoPilotTab } from "./copilot-tab";
import { NotesTab } from "./notes-tab";
import { OverviewTab, type PreparedEmails } from "./overview-tab";
import { ScreenshotsTab } from "./screenshots-tab";
import { SpeakersTab } from "./speakers-tab";
import { TextTab } from "./text-tab";
import { TranscriptTab } from "./transcript-tab";
import { useMeeting } from "./use-meeting";
import { useMeetingForm } from "./use-meeting-form";

/** What was asked for. A new object asks again, for the same meeting too. */
export interface MeetingRequest {
  id: string;
  tab: MeetingTab;
}

interface Props {
  request: MeetingRequest;
  onClose: () => void;
  onChanged: () => void;
  /** Whether there are edits that closing would lose. */
  onUnsaved: (unsaved: boolean) => void;
  clients: string[];
  projectsByClient: Record<string, string[]>;
}

function when(m: SessionFull): string {
  const start = Date.parse(m.started_at ?? "");
  const end = Date.parse(m.ended_at ?? "");
  return [
    Number.isNaN(start) ? "" : new Date(start).toLocaleString(),
    start < end ? formatDuration(Math.round((end - start) / 1000)) : "",
    m.client, m.project,
  ].filter(Boolean).join(" · ");
}

const count = (n: number) => (n ? ` (${n})` : "");

/** A meeting's details, beside whatever it was opened from. */
export function MeetingPanel(props: Props) {
  // Made anew for each meeting: nothing of one can show up in another.
  return <OneMeeting key={props.request.id} {...props} />;
}

function OneMeeting({
  request, onClose, onChanged, onUnsaved, clients, projectsByClient,
}: Props) {
  const m = useMeeting(request.id, onChanged);
  const { meeting } = m;
  const form = useMeetingForm(m, clients);
  const { unsaved } = form;

  // Kept while the tabs change: they exist nowhere else until opened.
  const [emails, setEmails] = useState<PreparedEmails | null>(null);
  const [asked, setAsked] = useState(request);
  const [tab, setTab] = useState<MeetingTab>(request.tab);
  if (asked !== request) {
    setAsked(request);
    setTab(request.tab);
  }
  useEffect(() => {
    onUnsaved(unsaved);
    return () => onUnsaved(false);
  }, [onUnsaved, unsaved]);

  if (!meeting) {
    return (
      <SidePanel title="Meeting" onClose={onClose}>
        {m.failed ? (
          <SpaceBetween size="s">
            <Status type="error">
              The meeting could not be opened: {m.failed}
            </Status>
            <Button onClick={() => void m.reload().catch(() => {})}>Try again</Button>
          </SpaceBetween>
        ) : <Status type="loading">Opening the meeting</Status>}
      </SidePanel>
    );
  }

  const unnamed = meeting.summary ? countUnnamed(meeting.speakers) : 0;
  const views: Record<MeetingTab, Omit<TabsProps.Tab, "id">> = {
    overview: {
      label: "Overview",
      content: (
        <OverviewTab
          m={m}
          meeting={meeting}
          form={form}
          clients={clients}
          projectsByClient={projectsByClient}
          emails={emails}
          onEmails={setEmails}
          onTab={setTab}
        />
      ),
    },
    notes: {
      label: `Notes${form.values.notes ? " •" : ""}`,
      content: <NotesTab form={form} />,
    },
    transcript: {
      label: `Transcript${count(meeting.segments.length)}`,
      disabled: !meeting.segments.length,
      disabledReason: "There is no transcript yet. Choose Process on Overview.",
      content: <TranscriptTab meeting={meeting} />,
    },
    speakers: {
      label: `Speakers${count(countPeople(meeting.speakers))}`,
      disabled: !Object.keys(meeting.speakers).length,
      disabledReason: "Speakers are known once the meeting is processed.",
      content: <SpeakersTab meeting={meeting} onChanged={m.refresh} />,
    },
    summary: {
      label: "Summary",
      disabled: !meeting.summary,
      disabledReason: "There is no summary yet.",
      content: <TextTab text={meeting.summary} />,
    },
    actions: {
      label: "Actions",
      disabled: !meeting.action_items,
      disabledReason: "There are no action items yet.",
      content: <TextTab text={meeting.action_items} />,
    },
    decisions: {
      label: "Decisions",
      disabled: !meeting.decisions,
      disabledReason: "There are no decisions yet.",
      content: <TextTab text={meeting.decisions} />,
    },
    requirements: {
      label: "Requirements",
      disabled: !meeting.requirements,
      disabledReason: "There are no requirements yet.",
      content: <TextTab text={meeting.requirements} />,
    },
    screenshots: {
      label: `Screenshots${count(meeting.screenshots?.length ?? 0)}`,
      disabled: !meeting.screenshots?.length,
      disabledReason: "No screenshots were taken.",
      content: <ScreenshotsTab meeting={meeting} />,
    },
    copilot: {
      label: `Co-Pilot${count(meeting.copilot_ticks?.length ?? 0)}`,
      disabled: !meeting.copilot_ticks?.length && !meeting.copilot_board?.length,
      disabledReason: "The Co-Pilot was not used in this meeting.",
      content: <CoPilotTab meeting={meeting} />,
    },
  };

  return (
    <SidePanel title={meeting.display_name || "Meeting"} onClose={onClose}>
      <SpaceBetween size="s">
        <Box color="text-body-secondary">{when(meeting)}</Box>
        {unnamed > 0 && tab !== "speakers" && (
          <Box>
            {unnamed === 1 ? "1 speaker has no name yet. " : `${unnamed} speakers have no name yet. `}
            <Link onFollow={(e) => { e.preventDefault(); setTab("speakers"); }}>Name them</Link>
          </Box>
        )}
        {unsaved && tab !== "overview" && tab !== "notes" && (
          <Status type="warning">
            You have changes that are not saved.{" "}
            <Link onFollow={(e) => { e.preventDefault(); void form.save(); }}>Save them</Link>
          </Status>
        )}
        <Tabs
          ariaLabel="Meeting details"
          activeTabId={tab}
          onChange={({ detail }) => setTab(detail.activeTabId as MeetingTab)}
          tabs={MEETING_TABS.map((id) => ({ id, ...views[id] }))}
        />
      </SpaceBetween>
    </SidePanel>
  );
}
