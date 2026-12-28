"use client";

import { useEffect, useMemo, useState } from "react";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import Badge, { type BadgeProps } from "@cloudscape-design/components/badge";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import {
  api, computeItemHash, type DecisionStatus, type ItemStatusDoc,
  type SessionSummary,
} from "@/lib/api";
import { parseDecisions, type ParsedDecision } from "@/lib/decisions";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { DataTable } from "@/components/common/data-table";
import { SidePanel } from "@/components/shell/side-panel";

interface Decision extends ParsedDecision {
  itemHash: string;
  status: DecisionStatus;
  client: string;
  meeting: string;
  sessionId: string;
  startedAt: string;
}

const STATUS: Record<DecisionStatus, { label: string; color: BadgeProps["color"] }> = {
  active: { label: "Active", color: "blue" },
  implemented: { label: "Implemented", color: "green" },
  superseded: { label: "Superseded", color: "grey" },
};
const STATUSES = Object.keys(STATUS) as DecisionStatus[];
const ALL: SelectProps.Option = { value: "", label: "All statuses" };
const ALL_CLIENTS: SelectProps.Option = { value: "", label: "All clients" };

const rowId = (d: Decision) => `${d.sessionId}|${d.itemHash}`;
const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : "");

async function readDecisions(sessions: SessionSummary[]): Promise<Decision[]> {
  const perSession = await Promise.all(sessions.map((s) =>
    Promise.all(parseDecisions(s.decisions).map(async (d): Promise<Decision> => ({
      ...d,
      itemHash: await computeItemHash(d.hashSource),
      status: "active",
      client: s.client,
      meeting: s.display_name,
      sessionId: s.session_id,
      startedAt: s.started_at ?? "",
    })))));
  return perSession.flat();
}

interface Props {
  sessions: SessionSummary[];
  onOpenSession: OpenMeeting;
}

export function DecisionsView({ sessions, onOpenSession }: Props) {
  const [found, setFound] = useState<Decision[] | null>(null);
  const [saved, setSaved] = useState<Record<string, ItemStatusDoc>>({});
  const [status, setStatusFilter] = useState<SelectProps.Option>(ALL);
  const [client, setClientFilter] = useState<SelectProps.Option>(ALL_CLIENTS);
  // A new object asks again, for the same decision too.
  const [asked, setAsked] = useState<{ id: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.listAllItemStatus()
      .then((r) => { if (!cancelled) setSaved(r.sessions || {}); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void readDecisions(sessions).then((d) => { if (!cancelled) setFound(d); });
    return () => { cancelled = true; };
  }, [sessions]);

  const decisions = useMemo(() => (found ?? []).map((d) => ({
    ...d, status: saved[d.sessionId]?.decisions?.[d.itemHash]?.status ?? d.status,
  })), [found, saved]);

  const clients = useMemo(
    () => [...new Set(decisions.map((d) => d.client).filter(Boolean))].sort(),
    [decisions]);

  const rows = decisions.filter((d) =>
    (!status.value || d.status === status.value)
    && (!client.value || d.client === client.value));
  const open = decisions.find((d) => rowId(d) === asked?.id) ?? null;

  const setStatus = async (d: Decision, next: DecisionStatus) => {
    const before = saved[d.sessionId]?.decisions?.[d.itemHash];
    const put = (entry: typeof before) => setSaved((prev) => {
      const doc = prev[d.sessionId] ?? { follow_ups: {}, decisions: {} };
      const entries = { ...doc.decisions };
      if (entry) entries[d.itemHash] = entry;
      else delete entries[d.itemHash];
      return { ...prev, [d.sessionId]: { ...doc, decisions: entries } };
    });
    put({ status: next, updated_at: new Date().toISOString() });
    try {
      await api.setDecisionStatus(d.sessionId, d.itemHash, next);
    } catch (e) {
      put(before);
      toast.error("The status was not saved", {
        description: e instanceof Error ? e.message : String(e),
      });
    }
  };

  const count = (s: DecisionStatus) => decisions.filter((d) => d.status === s).length;

  return (
    <>
      <DataTable<Decision>
        id="decisions"
        title="Decisions"
        description={navView("decisions")?.description}
        noun={["decision", "decisions"]}
        items={rows}
        total={decisions.length}
        rowId={rowId}
        loading={found === null}
        empty="No decisions yet. They are read from each meeting when it is processed."
        activeId={asked?.id}
        searchPlaceholder="Find a decision"
        searchText={(d) => [
          d.title, d.decided, d.rationale, d.alternatives, d.owner, d.impact,
          d.meeting, d.client,
        ].join(" ")}
        filterKey={[status.value, client.value].filter(Boolean).join("|")}
        onClearFilters={() => { setStatusFilter(ALL); setClientFilter(ALL_CLIENTS); }}
        filters={(
          <SpaceBetween direction="horizontal" size="xs">
            <Select
              ariaLabel="Status"
              selectedOption={status}
              onChange={({ detail }) => setStatusFilter(detail.selectedOption)}
              options={[ALL, ...STATUSES.map((s) => ({
                value: s, label: STATUS[s].label, labelTag: String(count(s)),
              }))]}
            />
            <Select
              ariaLabel="Client"
              selectedOption={client}
              onChange={({ detail }) => setClientFilter(detail.selectedOption)}
              options={[ALL_CLIENTS, ...clients.map((c) => ({ value: c, label: c }))]}
              filteringType={clients.length > 10 ? "auto" : "none"}
            />
          </SpaceBetween>
        )}
        defaultSort={{ columnId: "date", descending: true }}
        columns={[
          {
            id: "title",
            header: "Decision",
            isRowHeader: true,
            sortingField: "title",
            minWidth: 220,
            cell: (d) => (
              <Link
                href="#"
                onFollow={(e) => { e.preventDefault(); setAsked({ id: rowId(d) }); }}
              >
                {d.title}
              </Link>
            ),
          },
          {
            id: "status",
            header: "Status",
            rank: 2,
            sortingField: "status",
            cell: (d) => <Badge color={STATUS[d.status].color}>{STATUS[d.status].label}</Badge>,
          },
          { id: "client", header: "Client", minWidth: 130, rank: 1, sortingField: "client", cell: (d) => d.client || "-" },
          { id: "owner", header: "Owner", minWidth: 140, sortingField: "owner", cell: (d) => d.owner || "-" },
          { id: "meeting", header: "Meeting", minWidth: 180, sortingField: "meeting", cell: (d) => d.meeting },
          { id: "date", header: "Date", sortingField: "startedAt", cell: (d) => day(d.startedAt) },
        ]}
      />
      {open && (
        <SidePanel title={open.title} request={asked} onClose={() => setAsked(null)}>
          <SpaceBetween size="l">
            <FormField label="Status">
              <Select
                selectedOption={{ value: open.status, label: STATUS[open.status].label }}
                onChange={({ detail }) =>
                  void setStatus(open, detail.selectedOption.value as DecisionStatus)}
                options={STATUSES.map((s) => ({ value: s, label: STATUS[s].label }))}
              />
            </FormField>
            <KeyValuePairs
              items={[
                { label: "Decided", value: open.decided },
                { label: "Rationale", value: open.rationale },
                { label: "Alternatives considered", value: open.alternatives },
                { label: "Owner", value: open.owner },
                { label: "Impact", value: open.impact },
                { label: "Meeting", value: `${open.meeting} (${day(open.startedAt)})` },
              ].filter((i) => i.value)}
            />
            <Button onClick={() => onOpenSession(open.sessionId, "decisions")}>
              Open meeting
            </Button>
          </SpaceBetween>
        </SidePanel>
      )}
    </>
  );
}
