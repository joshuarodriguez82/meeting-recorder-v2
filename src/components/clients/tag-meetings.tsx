"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { TableProps } from "@cloudscape-design/components/table";
import { api, type SessionSummary } from "@/lib/api";
import { pluralMeetings } from "@/lib/client-admin";
import { meetingsOf } from "@/lib/client-roster";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";

const MEETINGS = ["meeting", "meetings"] as const;
const SURE = 0.75;
const NONE: string[] = [];

interface Target {
  client: string;
  project?: string;
  onClose: () => void;
  onTagged: () => void;
}

interface Row {
  id: string;
  name: string;
  date: string;
  now: string;
}

/** A list of meetings to choose from, and the button that files them. */
function Choose<T extends Row>({
  client, project, onClose, onTagged, title, intro, items, start = NONE, columns, empty, children,
}: Target & {
  title: string;
  intro: ReactNode;
  /** Null while there is no list to show; `children` says why. */
  items: T[] | null;
  start?: string[];
  columns: TableProps.ColumnDefinition<T>[];
  empty: string;
  children?: ReactNode;
}) {
  // Null until something is picked: the suggestions come in later.
  const [picked, setPicked] = useState<ReadonlySet<string> | null>(null);
  const ids = useMemo(() => picked ?? new Set(start), [picked, start]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const to = project || client;
  const tag = async () => {
    setBusy(true);
    setError("");
    try {
      const { updated } = await api.bulkTag([...ids], client, project);
      toast.success(`Tagged ${pluralMeetings(updated)} to ${to}`);
      onTagged();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      visible
      size="large"
      header={title}
      onDismiss={() => { if (!busy) onClose(); }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} disabled={!ids.size} onClick={() => void tag()}>
            {ids.size ? `Tag ${pluralMeetings(ids.size)}` : "Tag meetings"}
          </Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <SpaceBetween size="m">
        <Box color="text-body-secondary">{intro}</Box>
        {children}
        {items && (
          <DataTable<T>
            id="tag-meetings"
            embedded
            plainWhenShort
            title="Meetings"
            noun={MEETINGS}
            items={items}
            rowId={(m) => m.id}
            columns={columns}
            selection={{ ids, onChange: setPicked, nameOf: (m) => m.name }}
            searchText={(m) => `${m.name} ${m.now}`}
            searchPlaceholder="Find a meeting"
            empty={empty}
          />
        )}
        {error && <Alerted header="The meetings were not tagged">{error}</Alerted>}
      </SpaceBetween>
    </Modal>
  );
}

const NAME: TableProps.ColumnDefinition<Row> = {
  id: "name", header: "Meeting", isRowHeader: true, sortingField: "name", minWidth: 220, cell: (m) => m.name,
};
const DATE: TableProps.ColumnDefinition<Row> = {
  id: "date", header: "Date", sortingField: "date", minWidth: 150, cell: (m) => shortDate(m.date),
};
const now = (header: string): TableProps.ColumnDefinition<Row> => ({
  id: "now", header, sortingField: "now", cell: (m) => m.now || "-",
});
const WITH_CLIENT = [NAME, DATE, now("Client now")];
const WITH_PROJECT = [NAME, DATE, now("Project now")];

const row = (s: SessionSummary, tag: string): Row =>
  ({ id: s.session_id, name: s.display_name, date: s.started_at, now: tag });

/** Files meetings under a client: any that is not there yet. */
export function TagToClient({ sessions, ...target }: Target & { sessions: SessionSummary[] }) {
  const mine = new Set(meetingsOf(target.client, sessions));
  return (
    <Choose
      {...target}
      title={`Tag meetings to ${target.client}`}
      intro="A meeting has one client. Tagging one that has another moves it."
      items={sessions.filter((s) => !mine.has(s)).map((s) => row(s, s.client))}
      columns={WITH_CLIENT}
      empty="Every meeting is with this client already."
    />
  );
}

/** Files a client's meetings under one of its projects. */
export function TagToProject({ sessions, ...target }: Target & {
  project: string;
  sessions: SessionSummary[];
}) {
  return (
    <Choose
      {...target}
      title={`Tag meetings to ${target.project}`}
      intro={`Meetings with ${target.client}. One of another client has to be tagged to ${target.client} first.`}
      items={meetingsOf(target.client, sessions)
        .filter((s) => s.project !== target.project).map((s) => row(s, s.project))}
      columns={WITH_PROJECT}
      empty={`${target.client} has no meetings outside this project.`}
    />
  );
}

interface Suggestion extends Row {
  confidence: number;
  reason: string;
}

const SUGGESTED: TableProps.ColumnDefinition<Suggestion>[] = [
  {
    ...NAME,
    cell: (m) => (
      <>
        {m.name}
        <Box variant="small" display="block">{m.reason}</Box>
      </>
    ),
  } as TableProps.ColumnDefinition<Suggestion>,
  DATE as TableProps.ColumnDefinition<Suggestion>,
  {
    id: "confidence", header: "Match", sortingField: "confidence", width: 110,
    cell: (m) => (
      <Badge color={m.confidence >= SURE ? "green" : "grey"}>{Math.round(m.confidence * 100)}%</Badge>
    ),
  },
];

/** Asks the AI which meetings are with this client. */
export function SuggestMeetings(target: Target) {
  const { client } = target;
  const [found, setFound] = useState<Suggestion[] | null>(null);
  const [error, setError] = useState("");
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    let gone = false;
    api.suggestTagging(client)
      .then(({ suggestions }) => {
        if (gone) return;
        setFound(suggestions.map((s) => ({
          id: s.session_id, name: s.display_name, date: s.started_at, now: "",
          confidence: s.confidence, reason: s.reason,
        })));
      })
      .catch((e) => { if (!gone) setError(e instanceof Error ? e.message : String(e)); });
    return () => { gone = true; };
  }, [client, asked]);
  const sure = useMemo(
    () => found?.filter((s) => s.confidence >= SURE).map((s) => s.id), [found]);
  return (
    <Choose
      {...target}
      title={`Suggested meetings for ${client}`}
      intro={`Your AI service reads the names and summaries of up to 50 meetings that are not with ${client}. The sure ones are picked already.`}
      items={found}
      start={sure}
      columns={SUGGESTED}
      empty="No meeting looks like it is with this client."
    >
      {!found && !error && <Status type="loading">Reading your meetings</Status>}
      {error && (
        <Alerted header="No suggestions came back">
          <SpaceBetween size="xs">
            <div>{error}</div>
            <Button onClick={() => { setError(""); setAsked((n) => n + 1); }}>Try again</Button>
          </SpaceBetween>
        </Alerted>
      )}
    </Choose>
  );
}
