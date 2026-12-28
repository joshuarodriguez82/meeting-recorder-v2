"use client";

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ButtonDropdown from "@cloudscape-design/components/button-dropdown";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { TableProps } from "@cloudscape-design/components/table";
import Toggle from "@cloudscape-design/components/toggle";
import type { Meeting } from "@/lib/api";
import { counted } from "@/lib/table-prefs";
import { autoRecordBlock, captureCounts, dayName, isAllDay, isOver, meetingKey, timeAgo } from "@/lib/upcoming";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";
import type { Calendar } from "./use-calendar";

const time = (iso: string) =>
  new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const isNow = (m: Meeting) => Date.parse(m.start) <= Date.now() && !isOver(m);

// The same function each time: the table knows its sorted column by it.
const byStart = (a: Meeting, b: Meeting) => Date.parse(a.start) - Date.parse(b.start);
const bySubject = (a: Meeting, b: Meeting) => a.subject.localeCompare(b.subject);

/** Why what is shown may be old or bare. Never just fewer meetings. */
function CalendarProblems({ calendar }: { calendar: Calendar }) {
  const { capture, extension } = calendar;
  return (
    <>
      {capture?.authRedirect === true && (
        <Alert type="error" header="Outlook Web is signed out in Chrome">
          The last capture came to a sign-in page and read nothing, so
          these meetings are from the one before. Open outlook.office.com
          in Chrome, sign in, and run Capture &amp; Send.
        </Alert>
      )}
      {capture?.authRedirect !== true && capture?.calendarUnreadable === true && (
        <Alert type="warning" header="The last capture could not read the calendar">
          Outlook Web opened, with no meetings and no text. That is usually
          a sign-in question or a change in Outlook, not an empty week.
          These meetings are from the capture before. Open
          outlook.office.com in Chrome, see that the calendar loads, and
          run Capture &amp; Send.
        </Alert>
      )}
      {extension?.status === "update_available" && (
        <Alert type="warning" header="The Chrome extension is out of date">
          Version {extension.last_seen_version ?? "?"} read these meetings,
          and this app comes with {extension.bundled_version}. Join links,
          attendees and invite texts come from it. In Settings, under
          Templates &amp; Integrations, install the extension files again,
          reload it in chrome://extensions, and run Capture &amp; Send.
        </Alert>
      )}
    </>
  );
}

/** What the last capture did, for when detail is missing: not reached,
 *  or opened and nothing in it. */
function CaptureReport({ capture }: { capture: Record<string, unknown> }) {
  const fields = Array.isArray(capture.responseKeyNames) ? capture.responseKeyNames as string[] : [];
  return (
    <ExpandableSection headerText="What the last capture found" variant="footer">
      <SpaceBetween size="s">
        <ColumnLayout columns={3} variant="text-grid">
          {captureCounts(capture).map(({ label, value }) => (
            <div key={label}>
              <Box variant="awsui-key-label">{label}</Box>
              {value}
            </div>
          ))}
        </ColumnLayout>
        <Box variant="small" display="block">
          Meetings opened and no join links at all means the link is not on
          the page. That is another problem than not reaching the meeting.
        </Box>
        {fields.length > 0 && (
          <Box variant="small" display="block">
            Outlook&apos;s replies had field names this version can&apos;t
            read yet: <code className="path">{fields.join(", ")}</code>
            {capture.responsesContainJoinShapedUrl === true
              && ". A join link is in them, so this list helps to find it."}
          </Box>
        )}
      </SpaceBetween>
    </ExpandableSection>
  );
}

/** Nothing captured must not look like a free week. */
function emptyText({ state }: Calendar): string {
  if (state?.source !== "extension") {
    return "No meetings in the next 7 days, or no calendar is connected.";
  }
  const kept = state.event_count ?? 0;
  const how = kept && state.last_import_path && state.last_import_path !== "structured"
    ? ", read from the page's text" : "";
  const last = state.last_capture_at
    ? `The last capture was ${timeAgo(state.last_capture_at)}, with ${counted(kept, ["meeting", "meetings"])}${how}.`
    : "It has never sent a capture.";
  return `No meetings from the Chrome extension. ${last} Open Outlook Web and choose Capture & Send in the extension.`;
}

export function Upcoming({
  meetings, loading, calendar, recording, openKey, onOpen, onUse, onBrief, onRefresh,
}: {
  meetings: Meeting[];
  loading: boolean;
  calendar: Calendar;
  recording: boolean;
  /** The meeting whose invite is open. */
  openKey: string | null;
  onOpen: (m: Meeting) => void;
  onUse: (m: Meeting) => void;
  onBrief: (m: Meeting) => void;
  onRefresh: () => void;
}) {
  const { autoRecord, next, blocklist } = calendar;

  const willRecord = (m: Meeting) => {
    if (isOver(m)) return "";
    const block = autoRecordBlock(m, blocklist);
    switch (block?.why) {
      case "all-day": return "Manual only";
      case "subject": return "Auto-record off";
      case "pattern": return `Skipped: matches "${block.pattern}" in Settings`;
      default: return autoRecord ? <Status type="success">Records itself</Status> : "";
    }
  };
  const menu = (m: Meeting) => {
    const block = autoRecordBlock(m, blocklist);
    return [
      {
        id: "brief", text: "Write a brief", disabled: recording,
        disabledReason: "A recording is in progress",
      },
      ...(!block ? [{ id: "block", text: "Never auto-record", description: "The whole series" }] : []),
      ...(block?.why === "subject" ? [{ id: "block", text: "Auto-record again" }] : []),
    ];
  };

  const columns: TableProps.ColumnDefinition<Meeting>[] = [
    {
      id: "when", header: "When", width: 230, sortingComparator: byStart,
      cell: (m) => (
        <>
          {dayName(new Date(m.start))}
          {isAllDay(m) ? ", all day" : ` ${time(m.start)} to ${time(m.end)}`}
          {isNow(m) && <div><Status type="in-progress">Now</Status></div>}
        </>
      ),
    },
    {
      id: "subject", header: "Meeting", minWidth: 220, sortingComparator: bySubject, isRowHeader: true,
      cell: (m) => (
        <>
          <Link href="#" onFollow={(e) => { e.preventDefault(); onOpen(m); }}>
            {m.subject || "Untitled"}
          </Link>
          {m.source === "extension" && <Box variant="small" display="block">From Outlook Web</Box>}
        </>
      ),
    },
    { id: "auto", header: "Auto-record", width: 190, cell: willRecord },
    {
      id: "actions", header: "Actions", width: 160,
      cell: (m) => !isOver(m) && (
        <div className="row-actions">
          <Button
            ariaLabel={`Use ${m.subject}`}
            disabled={recording}
            disabledReason="A recording is in progress"
            onClick={() => onUse(m)}
          >
            Use
          </Button>
          <ButtonDropdown
            variant="inline-icon"
            expandToViewport
            ariaLabel={`More for ${m.subject}`}
            items={menu(m)}
            onItemClick={({ detail }) => {
              if (detail.id === "brief") onBrief(m);
              else void calendar.toggleBlock(m);
            }}
          />
        </div>
      ),
    },
  ];

  return (
    <SpaceBetween size="m">
      <CalendarProblems calendar={calendar} />
      <DataTable
        id="upcoming"
        section
        title="Upcoming meetings"
        description={autoRecord && next
          ? `Next to record itself: ${next.subject}, ${dayName(new Date(next.start))} ${time(next.start)}`
          : `The next 7 days.${recording ? "" : " Use fills in the form above."}`}
        noun={["meeting", "meetings"]}
        items={meetings}
        rowId={meetingKey}
        columns={columns}
        defaultSort={{ columnId: "when" }}
        searchText={(m) => [m.subject, m.organizer, m.location, ...(m.attendees ?? [])].join(" ")}
        searchPlaceholder="Find a meeting"
        loading={loading && !meetings.length}
        empty={emptyText(calendar)}
        activeId={openKey}
        actions={(
          <SpaceBetween direction="horizontal" size="m" alignItems="center">
            <Toggle
              checked={autoRecord}
              disabled={calendar.saving}
              onChange={({ detail }) => void calendar.switchAutoRecord(detail.checked, recording)}
            >
              Auto-record
            </Toggle>
            <Button iconName="refresh" loading={loading} onClick={onRefresh}>Refresh</Button>
          </SpaceBetween>
        )}
        footer={calendar.capture ? <CaptureReport capture={calendar.capture} /> : undefined}
      />
    </SpaceBetween>
  );
}
