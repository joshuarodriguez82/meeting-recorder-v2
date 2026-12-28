"use client";

import { useMemo, useState } from "react";
import Badge, { type BadgeProps } from "@cloudscape-design/components/badge";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type Commitment } from "@/lib/api";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { calendarDay, shortDate } from "@/lib/short-date";
import { useLoaded } from "@/lib/use-loaded";
import { useOnReturn } from "@/lib/use-on-return";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { SidePanel } from "@/components/shell/side-panel";

type State = Commitment["status"];

const STATUS: Record<State, { label: string; color: BadgeProps["color"] }> = {
  awaiting: { label: "Awaiting", color: "blue" },
  delivered: { label: "Delivered", color: "green" },
  dismissed: { label: "Dismissed", color: "grey" },
};
const STATUSES = Object.keys(STATUS) as State[];
const OVERDUE = "overdue";
const ALL: SelectProps.Option = { value: "", label: "All statuses" };
const ALL_CLIENTS: SelectProps.Option = { value: "", label: "All clients" };
const ALL_SIDES: SelectProps.Option = { value: "", label: "Both sides" };
const SIDES: SelectProps.Option[] = [
  { value: "customer", label: "Customer" },
  { value: "internal", label: "Internal" },
];
const sideName = (side: string) => SIDES.find((s) => s.value === side)?.label ?? "";
const option = (s: State): SelectProps.Option => ({ value: s, label: STATUS[s].label });

const rowId = (c: Commitment) => c.commitment_id;
const isOverdue = (c: Commitment) => c.status === "awaiting" && c.is_overdue;
// The overdue ones first, then what is still to come, then the rest.
const rank = (c: Commitment) => (isOverdue(c) ? 0 : 1 + STATUSES.indexOf(c.status));
const byDue = (a: Commitment, b: Commitment) =>
  (a.due_date_iso || "9999").localeCompare(b.due_date_iso || "9999");
const byStatus = (a: Commitment, b: Commitment) => rank(a) - rank(b) || byDue(a, b);

function StatusBadge({ of }: { of: Commitment }) {
  return isOverdue(of)
    ? <Badge color="red">Overdue</Badge>
    : <Badge color={STATUS[of.status].color}>{STATUS[of.status].label}</Badge>;
}

/** What somebody promised in a meeting, until it is there. */
export function CommitmentsView({ onOpenSession }: { onOpenSession: OpenMeeting }) {
  const found = useLoaded(() => api.listCommitments({}).then((r) => r.commitments ?? []));
  const [status, setStatusFilter] = useState<SelectProps.Option>(option("awaiting"));
  const [client, setClient] = useState<SelectProps.Option>(ALL_CLIENTS);
  const [side, setSide] = useState<SelectProps.Option>(ALL_SIDES);
  // A new object asks again, for the same one too.
  const [asked, setAsked] = useState<{ id: string } | null>(null);
  // They are read from a meeting some time after it ended.
  useOnReturn(() => void found.again());

  const all = useMemo(() => found.data ?? [], [found.data]);
  const clients = useMemo(
    () => [...new Set(all.map((c) => c.session_client).filter(Boolean))].sort(), [all]);
  const rows = all.filter((c) =>
    (!status.value || (status.value === OVERDUE ? isOverdue(c) : c.status === status.value))
    && (!client.value || c.session_client === client.value)
    && (!side.value || c.side === side.value));
  const open = all.find((c) => rowId(c) === asked?.id) ?? null;

  const setStatus = async (c: Commitment, next: State) => {
    const put = (as: Commitment) => found.set(all.map((x) => (rowId(x) === rowId(c) ? as : x)));
    put({ ...c, status: next, resolved_at: next === "awaiting" ? "" : new Date().toISOString() });
    try {
      await api.updateCommitment(c.commitment_id, next);
      await found.again();
    } catch (e) {
      put(c);
      // Another one may have changed since.
      void found.again();
      toast.error("The status was not saved", { description: e instanceof Error ? e.message : String(e) });
    }
  };

  if (found.error && !found.data) {
    return (
      <Alerted header="The commitments could not be loaded">
        <SpaceBetween size="s">
          <div>{found.error instanceof Error ? found.error.message : String(found.error)}</div>
          <Button loading={found.loading} onClick={() => void found.again()}>Try again</Button>
        </SpaceBetween>
      </Alerted>
    );
  }
  const count = (of: (c: Commitment) => boolean) => String(all.filter(of).length);

  return (
    <>
      {!!found.error && (
        <Alerted type="warning" header="This list may be out of date">
          It could not be loaded again: {found.error instanceof Error ? found.error.message : String(found.error)}
        </Alerted>
      )}
      <DataTable<Commitment>
        id="commitments"
        title="Commitments"
        description={navView("commitments")?.description}
        noun={["commitment", "commitments"]}
        items={rows}
        total={all.length}
        rowId={rowId}
        loading={!found.data}
        empty="No commitments yet. They are read from each meeting after it is processed."
        activeId={asked?.id}
        searchPlaceholder="Find a commitment"
        searchText={(c) => [c.owner, c.description, c.quote, c.session_display_name, c.session_client].join(" ")}
        filterKey={[status.value, client.value, side.value].filter(Boolean).join("|")}
        onClearFilters={() => { setStatusFilter(ALL); setClient(ALL_CLIENTS); setSide(ALL_SIDES); }}
        actions={(
          <Button
            iconName="refresh"
            ariaLabel="Refresh"
            loading={found.loading && !!found.data}
            onClick={() => void found.again()}
          />
        )}
        filters={(
          <SpaceBetween direction="horizontal" size="xs">
            <Select
              ariaLabel="Status"
              selectedOption={status}
              onChange={({ detail }) => setStatusFilter(detail.selectedOption)}
              options={[
                { ...option("awaiting"), labelTag: count((c) => c.status === "awaiting") },
                { value: OVERDUE, label: "Overdue", labelTag: count(isOverdue) },
                { ...option("delivered"), labelTag: count((c) => c.status === "delivered") },
                { ...option("dismissed"), labelTag: count((c) => c.status === "dismissed") },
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
              ariaLabel="Side"
              selectedOption={side}
              onChange={({ detail }) => setSide(detail.selectedOption)}
              options={[ALL_SIDES, ...SIDES]}
            />
          </SpaceBetween>
        )}
        defaultSort={{ columnId: "status" }}
        columns={[
          {
            id: "description",
            header: "Commitment",
            isRowHeader: true,
            sortingField: "description",
            minWidth: 240,
            cell: (c) => (
              <Link
                href="#"
                onFollow={(e) => { e.preventDefault(); setAsked({ id: rowId(c) }); }}
              >
                {c.description}
              </Link>
            ),
          },
          { id: "status", header: "Status", rank: 2, sortingComparator: byStatus, cell: (c) => <StatusBadge of={c} /> },
          { id: "owner", header: "Owner", minWidth: 140, rank: 1, sortingField: "owner", cell: (c) => c.owner || "-" },
          { id: "side", header: "Side", sortingField: "side", cell: (c) => sideName(c.side) || "-" },
          { id: "due", header: "Due", rank: 1, brief: (c) => calendarDay(c.due_date_iso) && `due ${calendarDay(c.due_date_iso)}`, sortingComparator: byDue, cell: (c) => calendarDay(c.due_date_iso) || "-" },
          { id: "client", header: "Client", minWidth: 130, sortingField: "session_client", cell: (c) => c.session_client || "-" },
          { id: "meeting", header: "Meeting", minWidth: 180, sortingField: "session_display_name", cell: (c) => c.session_display_name || "-" },
        ]}
      />
      {open && (
        <SidePanel title={open.description} request={asked} onClose={() => setAsked(null)}>
          <SpaceBetween size="l">
            <FormField label="Status">
              <Select
                selectedOption={option(open.status)}
                onChange={({ detail }) => {
                  if (detail.selectedOption.value !== open.status) {
                    void setStatus(open, detail.selectedOption.value as State);
                  }
                }}
                options={STATUSES.map(option)}
              />
            </FormField>
            {isOverdue(open) && <StatusBadge of={open} />}
            <KeyValuePairs
              items={[
                { label: "Owner", value: [open.owner, sideName(open.side)].filter(Boolean).join(", ") },
                { label: "Due", value: calendarDay(open.due_date_iso) },
                { label: "What was said", value: open.quote && `"${open.quote}"` },
                { label: STATUS[open.status].label, value: open.status !== "awaiting" && open.resolved_at ? shortDate(open.resolved_at) : "" },
                { label: "Client", value: [open.session_client, open.session_project].filter(Boolean).join(" / ") },
                { label: "Meeting", value: open.session_display_name },
              ].filter((i) => i.value)}
            />
            <Button onClick={() => onOpenSession(open.session_id)}>Open meeting</Button>
          </SpaceBetween>
        </SidePanel>
      )}
    </>
  );
}
