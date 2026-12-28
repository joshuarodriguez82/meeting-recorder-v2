"use client";

import { useMemo, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type SessionSummary } from "@/lib/api";
import { followUpId, type FollowUp } from "@/lib/follow-ups";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { buildAliasIndex, canonicalId } from "@/lib/owner-grouping";
import { useFollowUps } from "@/lib/use-follow-ups";
import { useLoaded } from "@/lib/use-loaded";
import { DataTable } from "@/components/common/data-table";
import { OwnersDialog } from "@/components/follow-ups/owners-dialog";
import { SidePanel } from "@/components/shell/side-panel";

const OPEN: SelectProps.Option = { value: "open", label: "Open" };
const DONE: SelectProps.Option = { value: "done", label: "Done" };
const ALL: SelectProps.Option = { value: "", label: "All statuses" };
const ALL_CLIENTS: SelectProps.Option = { value: "", label: "All clients" };
const ALL_OWNERS: SelectProps.Option = { value: "", label: "All owners" };

const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : "");
const words = (f: FollowUp) => f.description || "(no description)";

interface Props {
  sessions: SessionSummary[];
  onOpenSession: OpenMeeting;
}

/** Every action item of every meeting, to find and to tick off. */
export function FollowUpsView({ sessions, onOpenSession }: Props) {
  const { items, setDone } = useFollowUps(sessions);
  // Without them each spelling of a name is an owner of its own.
  const aliases = useLoaded(() => api.getOwnerAliases().then((r) => r.aliases ?? []));
  const [status, setStatus] = useState<SelectProps.Option>(OPEN);
  const [client, setClient] = useState<SelectProps.Option>(ALL_CLIENTS);
  const [owner, setOwner] = useState<SelectProps.Option>(ALL_OWNERS);
  const [grouping, setGrouping] = useState(false);
  // A new object asks again, for the same one too.
  const [asked, setAsked] = useState<{ id: string } | null>(null);

  // One with two owners is under each of them.
  const all = useMemo(() => {
    const index = buildAliasIndex(aliases.data);
    return (items ?? []).map((f) => ({ ...f, owners: canonicalId(f.owner, index) }));
  }, [items, aliases.data]);
  const clients = useMemo(
    () => [...new Set(all.map((f) => f.client).filter(Boolean))].sort(), [all]);
  const owners = useMemo(() => {
    const found = new Map<string, { name: string; count: number }>();
    for (const o of all.flatMap((f) => f.owners)) {
      found.set(o.id, { name: o.display, count: (found.get(o.id)?.count ?? 0) + 1 });
    }
    return [...found].map(([id, o]) => ({ value: id, label: o.name, labelTag: String(o.count) }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [all]);
  // A group that was split up is no owner any more.
  const chosen = owners.find((o) => o.value === owner.value) ?? ALL_OWNERS;

  const rows = all.filter((f) =>
    (!status.value || f.done === (status.value === "done"))
    && (!client.value || f.client === client.value)
    && (!chosen.value || f.owners.some((o) => o.id === chosen.value)));
  const open = all.find((f) => followUpId(f) === asked?.id) ?? null;
  const openCount = all.filter((f) => !f.done).length;

  return (
    <>
      <DataTable<FollowUp>
        id="follow-ups"
        title="Follow-Ups"
        description={navView("follow-ups")?.description}
        noun={["follow-up", "follow-ups"]}
        items={rows}
        total={all.length}
        rowId={followUpId}
        loading={items === null}
        empty="No follow-ups yet. They are read from each meeting when it is processed."
        activeId={asked?.id}
        searchPlaceholder="Find a follow-up"
        searchText={(f) => [f.description, f.owner, f.meeting, f.client, f.due].join(" ")}
        filterKey={[status.value, client.value, chosen.value].filter(Boolean).join("|")}
        onClearFilters={() => { setStatus(ALL); setClient(ALL_CLIENTS); setOwner(ALL_OWNERS); }}
        actions={<Button onClick={() => setGrouping(true)}>Manage owners</Button>}
        filters={(
          <SpaceBetween direction="horizontal" size="xs">
            <Select
              ariaLabel="Status"
              selectedOption={status}
              onChange={({ detail }) => setStatus(detail.selectedOption)}
              options={[
                { ...OPEN, labelTag: String(openCount) },
                { ...DONE, labelTag: String(all.length - openCount) },
                ALL,
              ]}
            />
            <Select
              ariaLabel="Client"
              selectedOption={client}
              onChange={({ detail }) => setClient(detail.selectedOption)}
              options={[ALL_CLIENTS, ...clients.map((c) => ({ value: c, label: c }))]}
              filteringType={clients.length > 10 ? "auto" : "none"}
            />
            <Select
              ariaLabel="Owner"
              selectedOption={chosen}
              onChange={({ detail }) => setOwner(detail.selectedOption)}
              options={[ALL_OWNERS, ...owners]}
              filteringType={owners.length > 10 ? "auto" : "none"}
            />
          </SpaceBetween>
        )}
        defaultSort={{ columnId: "date", descending: true }}
        columns={[
          {
            id: "description",
            header: "Follow-up",
            isRowHeader: true,
            sortingField: "description",
            minWidth: 240,
            cell: (f) => (
              <Link
                href="#"
                onFollow={(e) => { e.preventDefault(); setAsked({ id: followUpId(f) }); }}
              >
                {words(f)}
              </Link>
            ),
          },
          {
            id: "status",
            header: "Status",
            rank: 2,
            sortingField: "done",
            cell: (f) => <Badge color={f.done ? "green" : "blue"}>{f.done ? "Done" : "Open"}</Badge>,
          },
          { id: "owner", header: "Owner", minWidth: 140, rank: 1, sortingField: "owner", cell: (f) => f.owner || "-" },
          { id: "due", header: "Due", minWidth: 130, sortingField: "due", brief: (f) => f.due && `due ${f.due}`, cell: (f) => f.due || "-" },
          { id: "client", header: "Client", minWidth: 130, sortingField: "client", cell: (f) => f.client || "-" },
          { id: "meeting", header: "Meeting", minWidth: 180, sortingField: "meeting", cell: (f) => f.meeting },
          { id: "date", header: "Date", sortingField: "startedAt", cell: (f) => day(f.startedAt) || "-" },
        ]}
      />
      {open && (
        <SidePanel title={words(open)} request={asked} onClose={() => setAsked(null)}>
          <SpaceBetween size="l">
            <FormField label="Status">
              <Select
                selectedOption={open.done ? DONE : OPEN}
                onChange={({ detail }) => void setDone(open, detail.selectedOption.value === "done")}
                options={[OPEN, DONE]}
              />
            </FormField>
            <KeyValuePairs
              items={[
                { label: "Owner", value: open.owner },
                { label: "Due", value: open.due },
                { label: "Client", value: open.client },
                { label: "Meeting", value: [open.meeting, day(open.startedAt)].filter(Boolean).join(", ") },
              ].filter((i) => i.value)}
            />
            <Button onClick={() => onOpenSession(open.sessionId, "actions")}>Open meeting</Button>
          </SpaceBetween>
        </SidePanel>
      )}
      {grouping && (
        <OwnersDialog
          names={all.map((f) => f.owner).filter(Boolean)}
          groups={aliases.data ?? []}
          onChanged={aliases.again}
          onClose={() => setGrouping(false)}
        />
      )}
    </>
  );
}
