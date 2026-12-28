"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Autosuggest from "@cloudscape-design/components/autosuggest";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { TableProps } from "@cloudscape-design/components/table";
import { api, type SessionSummary } from "@/lib/api";
import { reasonOf } from "@/lib/hub-form";
import type { HubMeetings as Meetings } from "@/lib/hub-meetings";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { counted } from "@/lib/table-prefs";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

const MEETINGS = ["meeting", "meetings"] as const;

interface Props {
  meetings: Meetings;
  clients: string[];
  onOpenSession?: OpenMeeting;
  onChanged?: () => void;
}

/**
 * Meetings the hub does not have, or not complete: those without a client
 * and those with a speaker who has no name. Each can be put right from
 * the panel. The backend then sends it, or corrects its record, by itself.
 */
export function HubMeetings({ meetings, clients, onOpenSession, onChanged }: Props) {
  // A new object each time, which brings the panel to the front again.
  const [open, setOpen] = useState<{ what: "client" | "names" } | null>(null);
  const { noClient, unnamed } = meetings;
  if (!noClient.length && !unnamed.length && !open) return null;
  return (
    <SpaceBetween size="xs">
      {noClient.length > 0 && (
        <div className="inline-edit">
          <Status type="warning">
            Not sent: {counted(noClient.length, MEETINGS)} without a client
          </Status>
          <Button onClick={() => setOpen({ what: "client" })}>Assign clients</Button>
        </div>
      )}
      {unnamed.length > 0 && (
        <div className="inline-edit">
          <Status type="warning">
            {counted(unnamed.length, MEETINGS)} with speakers who have no name yet
          </Status>
          <Button onClick={() => setOpen({ what: "names" })}>Name speakers</Button>
        </div>
      )}
      {open?.what === "client" && (
        <SidePanel title="Meetings without a client" request={open} onClose={() => setOpen(null)}>
          <NoClient items={noClient} clients={clients} onOpenSession={onOpenSession} onChanged={onChanged} />
        </SidePanel>
      )}
      {open?.what === "names" && (
        <SidePanel title="Speakers without a name" request={open} onClose={() => setOpen(null)}>
          <Unnamed items={unnamed} onOpenSession={onOpenSession} />
        </SidePanel>
      )}
    </SpaceBetween>
  );
}

function Title({ session, onOpen }: { session: SessionSummary; onOpen: () => void }) {
  return (
    <>
      <Link href="#" onFollow={(e) => { e.preventDefault(); onOpen(); }}>{session.display_name}</Link>
      <Box variant="small" display="block">{shortDate(session.started_at)}</Box>
    </>
  );
}

function NoClient({ items, clients, onOpenSession, onChanged }: Omit<Props, "meetings"> & {
  items: SessionSummary[];
}) {
  const columns: TableProps.ColumnDefinition<SessionSummary>[] = [
    {
      id: "name", header: "Meeting", isRowHeader: true,
      // In one cell: beside each other, neither fits the panel.
      cell: (s) => (
        <SpaceBetween size="xs">
          <Title session={s} onOpen={() => onOpenSession?.(s.session_id)} />
          <Assign key={s.session_id} session={s} clients={clients} onChanged={onChanged} />
        </SpaceBetween>
      ),
    },
  ];
  return (
    <DataTable
      id="hub-no-client"
      section
      plainWhenShort
      title="Not on the hub"
      description="A meeting goes to the hub project of its client."
      noun={MEETINGS}
      items={items}
      rowId={(s) => s.session_id}
      columns={columns}
      searchText={(s) => s.display_name}
      searchPlaceholder="Find a meeting"
      empty="Every processed meeting has a client."
    />
  );
}

function Assign({ session, clients, onChanged }: {
  session: SessionSummary;
  clients: string[];
  onChanged?: () => void;
}) {
  const [client, setClient] = useState("");
  const [busy, setBusy] = useState(false);
  const assign = async () => {
    const name = client.trim();
    if (!name || busy) return;
    setBusy(true);
    try {
      await api.patchSession(session.session_id, { client: name });
      toast.success(`Filed under ${name} and on its way to the hub`);
      onChanged?.();
    } catch (e) {
      toast.error(`Client not saved: ${reasonOf(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div
      className="ask-row"
      // Enter on a suggestion picks it. Otherwise it assigns what is there.
      onKeyDownCapture={(e) => {
        const at = e.target as HTMLElement;
        if (e.key === "Enter" && at.tagName === "INPUT" && !at.getAttribute("aria-activedescendant")) {
          void assign();
        }
      }}
    >
      <Autosuggest
        value={client}
        onChange={({ detail }) => setClient(detail.value)}
        options={clients.map((c) => ({ value: c }))}
        enteredTextLabel={(v) => `Use "${v}"`}
        ariaLabel={`Client for ${session.display_name}`}
        placeholder="Client"
        empty="None yet"
        expandToViewport
        disableBrowserAutocorrect
      />
      <Button loading={busy} disabled={!client.trim()} onClick={() => void assign()}>Assign</Button>
    </div>
  );
}

type Nameless = Meetings["unnamed"][number];

function Unnamed({ items, onOpenSession }: { items: Nameless[]; onOpenSession?: OpenMeeting }) {
  const columns: TableProps.ColumnDefinition<Nameless>[] = [
    {
      id: "name", header: "Meeting", isRowHeader: true,
      cell: ({ session: s }) => (
        <Title session={s} onOpen={() => onOpenSession?.(s.session_id, "speakers")} />
      ),
    },
    { id: "count", header: "Without a name", width: 150, sortingField: "count", cell: (m) => m.count },
  ];
  return (
    <DataTable
      id="hub-unnamed"
      section
      plainWhenShort
      title="Not complete on the hub"
      description="Open a meeting to name its speakers. Its record on the hub is then corrected."
      noun={MEETINGS}
      items={items}
      rowId={(m) => m.session.session_id}
      columns={columns}
      searchText={(m) => m.session.display_name}
      searchPlaceholder="Find a meeting"
      empty="Every speaker has a name."
    />
  );
}
