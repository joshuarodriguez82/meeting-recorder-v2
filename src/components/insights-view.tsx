"use client";

import { useMemo, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Tabs from "@cloudscape-design/components/tabs";
import {
  api, formatDuration, type InsightsRow, type InsightsSummary, type OpenActionItem,
  type OpenDecision, type SessionSummary, type StaleCommitment,
} from "@/lib/api";
import type { Column } from "@/lib/fit-columns";
import type { MeetingTab, OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { calendarDay } from "@/lib/short-date";
import { useAnswer } from "@/lib/use-answer";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

const PERIODS = [
  { value: "30d", label: "Last 30 days", days: 30 },
  { value: "90d", label: "Last 90 days", days: 90 },
  { value: "ytd", label: "This year" },
  { value: "all", label: "All time" },
];
const ALL_CLIENTS: SelectProps.Option = { value: "", label: "All clients" };
// What the backend calls a meeting without a client.
const UNTAGGED = "Untagged";

function sinceOf(period: string, now = new Date()): string | undefined {
  if (period === "all") return undefined;
  if (period === "ytd") return new Date(now.getFullYear(), 0, 1).toISOString();
  const days = PERIODS.find((p) => p.value === period)?.days ?? 30;
  return new Date(now.getTime() - days * 86_400_000).toISOString();
}

const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : "-");

interface Asked { period: string; client: string; since?: string }
interface Topic { phrase: string; client: string; count: number }

export function InsightsView({ sessions, clients, onOpenSession }: {
  sessions: SessionSummary[];
  clients: string[];
  onOpenSession: OpenMeeting;
}) {
  const [asked, setAsked] = useState<Asked>(() => ({ period: "90d", client: "", since: sinceOf("90d") }));
  const got = useAnswer(asked, (a) => api.getInsights({ since: a.since, client: a.client || undefined }));
  // A new object asks again, for the same topic too.
  const [topic, setTopic] = useState<Topic | null>(null);
  const change = (some: Partial<Asked>) => {
    const next = { ...asked, ...some };
    setTopic(null);
    setAsked({ ...next, since: sinceOf(next.period) });
  };
  const loops = got.answer?.open_loops.counts;

  return (
    <ContentLayout
      header={(
        <SpaceBetween size="m">
          <Header variant="h1" description={navView("insights")?.description}>Insights</Header>
          <SpaceBetween direction="horizontal" size="xs">
            <Select
              ariaLabel="Period"
              selectedOption={PERIODS.find((p) => p.value === asked.period) ?? null}
              onChange={({ detail }) => change({ period: detail.selectedOption.value })}
              options={PERIODS}
            />
            <Select
              ariaLabel="Client"
              selectedOption={asked.client ? { value: asked.client, label: asked.client } : ALL_CLIENTS}
              onChange={({ detail }) => change({ client: detail.selectedOption.value ?? "" })}
              options={[ALL_CLIENTS, ...clients.map((c) => ({ value: c, label: c }))]}
              filteringType={clients.length > 10 ? "auto" : "none"}
            />
          </SpaceBetween>
        </SpaceBetween>
      )}
    >
      {got.loading && <Container><Status type="loading">Reading the meetings</Status></Container>}
      {got.error && <Alerted header="The insights could not be loaded">{got.error}</Alerted>}
      {got.answer && loops && (
        <SpaceBetween size="l">
          <Container>
            <KeyValuePairs
              columns={3}
              items={[
                { label: "Meetings", value: String(got.answer.window.session_count) },
                { label: "Time recorded", value: formatDuration(got.answer.window.total_seconds) },
                {
                  label: "Open too long",
                  value: String(loops.stale_commitments + loops.un_implemented_decisions + loops.unchecked_action_items),
                },
              ]}
            />
          </Container>
          <TimeTables key={asked.client} time={got.answer.time_allocation} client={asked.client} />
          <Topics
            topics={got.answer.topics}
            asked={topic}
            onAsk={setTopic}
          />
          <OpenLoops loops={got.answer.open_loops} onOpenSession={onOpenSession} />
        </SpaceBetween>
      )}
      {topic && (
        <TopicPanel
          topic={topic}
          since={asked.since}
          sessions={sessions}
          onOpenSession={onOpenSession}
          onClose={() => setTopic(null)}
        />
      )}
    </ContentLayout>
  );
}

function TimeTables({ time, client }: { time: InsightsSummary["time_allocation"]; client: string }) {
  const tabs = [
    client
      ? { id: "project", label: "By project", noun: ["project", "projects"] as const, rows: time.by_project, empty: "None of these meetings has a project." }
      : { id: "client", label: "By client", noun: ["client", "clients"] as const, rows: time.by_client, empty: "No meetings in this period." },
    { id: "template", label: "By template", noun: ["template", "templates"] as const, rows: time.by_template, empty: "No meetings in this period." },
  ];
  return (
    <Tabs
      ariaLabel="Where the time went"
      tabs={tabs.map((t) => ({
        id: t.id,
        label: t.label,
        content: <TimeTable {...t} title={`Time ${t.label.toLowerCase()}`} />,
      }))}
    />
  );
}

function TimeTable({ id, title, noun, rows, empty }: {
  id: string; title: string; noun: readonly [string, string]; rows: InsightsRow[]; empty: string;
}) {
  const most = Math.max(...rows.map((r) => r.seconds), 1);
  const all = rows.reduce((sum, r) => sum + r.seconds, 0) || 1;
  return (
    <DataTable<InsightsRow>
      id={`insights-time-${id}`}
      section
      title={title}
      noun={noun}
      items={rows}
      rowId={(r) => r.label}
      empty={empty}
      plainWhenShort
      searchPlaceholder={`Find a ${noun[0]}`}
      searchText={(r) => r.label}
      columns={[
        { id: "label", header: noun[0].charAt(0).toUpperCase() + noun[0].slice(1), isRowHeader: true, sortingField: "label", width: 220, cell: (r) => r.label },
        {
          id: "time",
          header: "Time",
          sortingField: "seconds",
          cell: (r) => (
            <div className="time-bar">
              <div><div style={{ inlineSize: `${Math.max(1, (100 * r.seconds) / most)}%` }} /></div>
              <span>{formatDuration(r.seconds)}</span>
            </div>
          ),
        },
        { id: "share", header: "Share", width: 110, cell: (r) => `${Math.round((100 * r.seconds) / all)}%` },
      ]}
    />
  );
}

const topicId = (t: Topic) => `${t.client}|${t.phrase}`;

function Topics({ topics, asked, onAsk }: {
  topics: InsightsSummary["topics"]; asked: Topic | null; onAsk: (t: Topic) => void;
}) {
  const rows = useMemo(() => Object.entries(topics)
    .flatMap(([client, found]) => found.map((t): Topic => ({ ...t, client })))
    .sort((a, b) => b.count - a.count), [topics]);
  return (
    <DataTable<Topic>
      id="insights-topics"
      section
      title="Recurring topics"
      description="Names and terms that come up in more than one meeting of a client."
      noun={["topic", "topics"]}
      items={rows}
      rowId={topicId}
      activeId={asked && topicId(asked)}
      empty="Nothing comes up twice yet. Topics are found in the summaries of processed meetings."
      plainWhenShort
      searchPlaceholder="Find a topic"
      searchText={(t) => `${t.phrase} ${t.client}`}
      columns={[
        {
          id: "phrase",
          header: "Topic",
          isRowHeader: true,
          sortingField: "phrase",
          cell: (t) => <Link href="#" onFollow={(e) => { e.preventDefault(); onAsk({ ...t }); }}>{t.phrase}</Link>,
        },
        { id: "client", header: "Client", sortingField: "client", cell: (t) => t.client },
        { id: "count", header: "Meetings", sortingField: "count", cell: (t) => t.count },
      ]}
    />
  );
}

/** The meetings whose summary names a topic, in the period that shows. */
function TopicPanel({ topic, since, sessions, onOpenSession, onClose }: {
  topic: Topic; since?: string; sessions: SessionSummary[]; onOpenSession: OpenMeeting; onClose: () => void;
}) {
  const from = since ? new Date(since).getTime() : 0;
  const found = sessions
    .filter((s) => ((s.client || "").trim() || UNTAGGED) === topic.client
      && (s.summary || "").includes(topic.phrase)
      && new Date(s.started_at ?? 0).getTime() >= from)
    .sort((a, b) => (b.started_at || "").localeCompare(a.started_at || ""));
  return (
    <SidePanel title={topic.phrase} request={topic} onClose={onClose}>
      <DataTable<SessionSummary>
        id="insights-topic-meetings"
        embedded
        title={topic.client}
        noun={["meeting", "meetings"]}
        items={found}
        rowId={(s) => s.session_id}
        empty="The meetings changed since. Open Insights again."
        plainWhenShort
        searchPlaceholder="Find a meeting"
        searchText={(s) => `${s.display_name} ${s.project}`}
        columns={[
          {
            id: "name",
            header: "Meeting",
            isRowHeader: true,
            cell: (s) => (
              <Link href="#" onFollow={(e) => { e.preventDefault(); onOpenSession(s.session_id); }}>
                {s.display_name || "Untitled meeting"}
              </Link>
            ),
          },
          { id: "date", header: "Date", cell: (s) => day(s.started_at ?? "") },
          { id: "project", header: "Project", cell: (s) => s.project || "-" },
        ]}
      />
    </SidePanel>
  );
}

interface Loop { session_id: string; session_client: string; session_display_name: string; session_started_at: string }

/** The first column leads to the meeting, on the tab the row is from. */
function loopColumns<T extends Loop>(
  what: string, text: (row: T) => string, tab: MeetingTab, open: OpenMeeting,
  own: Column<T>[],
): Column<T>[] {
  return [
    {
      id: "text",
      header: what,
      isRowHeader: true,
      minWidth: 240,
      cell: (r) => (
        <Link href="#" onFollow={(e) => { e.preventDefault(); open(r.session_id, tab); }}>{text(r) || "-"}</Link>
      ),
    },
    ...own,
    { id: "client", header: "Client", minWidth: 130, sortingField: "session_client", cell: (r) => r.session_client || "-" },
    { id: "meeting", header: "Meeting", minWidth: 180, sortingField: "session_display_name", cell: (r) => r.session_display_name },
    { id: "date", header: "Date", sortingField: "session_started_at", cell: (r) => day(r.session_started_at) },
  ];
}
const loopText = (r: Loop) => `${r.session_client} ${r.session_display_name}`;

function OpenLoops({ loops, onOpenSession }: {
  loops: InsightsSummary["open_loops"]; onOpenSession: OpenMeeting;
}) {
  const { stale_commitments: late, un_implemented_decisions: decisions, unchecked_action_items: actions } = loops;
  return (
    <SpaceBetween size="xs">
      <Header variant="h2" description="Whatever the period is above.">Open too long</Header>
      <Tabs
        ariaLabel="Open too long"
        tabs={[
          {
            id: "commitments",
            label: `Commitments (${late.length})`,
            content: (
              <DataTable<StaleCommitment>
                id="insights-commitments"
                section
                title="Commitments"
                description="Overdue, or older than 30 days."
                noun={["commitment", "commitments"]}
                items={late}
                rowId={(c) => c.commitment_id}
                empty="No commitment waits too long."
                plainWhenShort
                searchPlaceholder="Find a commitment"
                searchText={(c) => `${c.description} ${c.owner} ${loopText(c)}`}
                columns={loopColumns("Commitment", (c) => c.description, "actions", onOpenSession, [
                  { id: "owner", header: "Owner", minWidth: 140, rank: 1, sortingField: "owner", cell: (c) => c.owner || "-" },
                  {
                    id: "due",
                    header: "Due",
                    minWidth: 120,
                    rank: 1,
                    brief: (c) => calendarDay(c.due_date_iso) && (
                      <>due {calendarDay(c.due_date_iso)}{c.is_overdue && ", overdue"}</>
                    ),
                    sortingField: "due_date_iso",
                    cell: (c) => (
                      <>{calendarDay(c.due_date_iso) || "-"}{c.is_overdue && <>{" "}<Badge color="red">Overdue</Badge></>}</>
                    ),
                  },
                ])}
              />
            ),
          },
          {
            id: "decisions",
            label: `Decisions (${decisions.length})`,
            content: (
              <DataTable<OpenDecision>
                id="insights-decisions"
                section
                title="Decisions"
                description="Still active after 30 days. Set them to implemented or superseded in Decisions."
                noun={["decision", "decisions"]}
                items={decisions}
                rowId={(d) => `${d.session_id}|${d.item_hash}`}
                empty="No decision waits too long."
                plainWhenShort
                searchPlaceholder="Find a decision"
                searchText={(d) => `${d.title} ${d.decided} ${loopText(d)}`}
                columns={loopColumns("Decision", (d) => d.title, "decisions", onOpenSession, [
                  { id: "decided", header: "Decided", minWidth: 180, whole: true, rank: 1, cell: (d) => d.decided || "-" },
                ])}
              />
            ),
          },
          {
            id: "actions",
            label: `Follow-ups (${actions.length})`,
            content: (
              <DataTable<OpenActionItem>
                id="insights-actions"
                section
                title="Follow-ups"
                description="Still open after 30 days."
                noun={["follow-up", "follow-ups"]}
                items={actions}
                rowId={(a) => `${a.session_id}|${a.item_hash}`}
                empty="No follow-up waits too long."
                plainWhenShort
                searchPlaceholder="Find a follow-up"
                searchText={(a) => `${a.description} ${a.owner} ${loopText(a)}`}
                columns={loopColumns("Follow-up", (a) => a.description, "actions", onOpenSession, [
                  { id: "owner", header: "Owner", minWidth: 140, rank: 1, sortingField: "owner", cell: (a) => a.owner || "-" },
                  { id: "due", header: "Due", minWidth: 130, rank: 1, brief: (a) => a.due && `due ${a.due}`, cell: (a) => a.due || "-" },
                ])}
              />
            ),
          },
        ]}
      />
    </SpaceBetween>
  );
}
