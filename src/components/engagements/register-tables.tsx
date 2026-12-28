"use client";

import { useState, type ReactNode } from "react";
import Badge, { type BadgeProps } from "@cloudscape-design/components/badge";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Tabs from "@cloudscape-design/components/tabs";
import type { EngagementRecord, EngagementRegister } from "@/lib/api";
import { isOver, lastRaised, said } from "@/lib/engagement";
import type { Column } from "@/lib/fit-columns";
import { counted } from "@/lib/table-prefs";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { DataTable } from "@/components/common/data-table";
import { SidePanel } from "@/components/shell/side-panel";

type Row = EngagementRecord;

/** One thing to tell of a record: in a column, or only beside the page. */
interface Field {
  key: string;
  label: string;
  column?: boolean;
  show?: (r: Row) => ReactNode;
}
interface Kind {
  id: string;
  label: string;
  noun: readonly [string, string];
  rows: Row[];
  text: "text" | "title";
  /** What is not over yet. Decisions are never open. */
  open?: number;
  fields: Field[];
  empty: string;
}

const text = (r: Row, key: string) => String(r[key] ?? "");
const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : "-");
const SEVERITY: Record<string, BadgeProps["color"]> = {
  critical: "severity-critical", high: "severity-high", medium: "severity-medium", low: "severity-low",
};

function kindsOf(r: EngagementRegister): Kind[] {
  const owner: Field = { key: "owner", label: "Owner", column: true };
  const due: Field = { key: "due", label: "Due", column: true };
  return [
    {
      id: "requirements", label: "Requirements", noun: ["requirement", "requirements"],
      rows: r.requirements, text: "text", open: r.counts.open_requirements,
      fields: [{ key: "kind", label: "Kind", column: true, show: (x) => said(x.kind) }],
      empty: "No meeting names a requirement yet.",
    },
    {
      id: "decisions", label: "Decisions", noun: ["decision", "decisions"],
      rows: r.decisions, text: "title",
      fields: [
        { key: "decided", label: "Decided", column: true },
        owner,
        { key: "rationale", label: "Rationale" },
        { key: "alternatives", label: "Alternatives considered" },
        { key: "impact", label: "Impact" },
      ],
      empty: "No meeting has a decision yet.",
    },
    {
      id: "actions", label: "Action items", noun: ["action item", "action items"],
      rows: r.action_items, text: "text", open: r.counts.open_action_items,
      fields: [owner, due],
      empty: "No meeting has an action item yet.",
    },
    {
      id: "questions", label: "Open questions", noun: ["question", "questions"],
      rows: r.open_questions, text: "text", open: r.counts.open_questions,
      fields: [],
      empty: "No meeting left a question open.",
    },
    ...(r.defects?.length ? [{
      id: "defects", label: "Defects", noun: ["defect", "defects"] as const,
      rows: r.defects, text: "title" as const, open: r.counts.open_defects,
      fields: [
        { key: "ref", label: "Reference", column: true },
        {
          key: "severity", label: "Severity", column: true,
          show: (x: Row) => <Badge color={SEVERITY[text(x, "severity")] ?? "grey"}>{said(x.severity)}</Badge>,
        },
        owner, due,
        { key: "disposition", label: "Scope", show: (x: Row) => said(x.disposition) },
      ],
      empty: "",
    }] : []),
    ...(r.copilot_followups?.length ? [{
      id: "copilot", label: "Co-Pilot", noun: ["suggestion", "suggestions"] as const,
      rows: r.copilot_followups, text: "text" as const, open: r.counts.open_copilot_followups,
      fields: [
        { key: "kind", label: "Kind", column: true, show: (x: Row) => said(x.kind) },
        { key: "answer", label: "Answer", column: true },
      ],
      empty: "",
    }] : []),
  ];
}

const byRaised = (a: Row, b: Row) => lastRaised(a).localeCompare(lastRaised(b));
const byMeetings = (a: Row, b: Row) => a.occurrences.length - b.occurrences.length;
const StatusBadge = ({ of }: { of: Row }) =>
  <Badge color={isOver(of) ? "green" : "blue"}>{said(of.status)}</Badge>;

/** The register, one table for each kind of record. */
export function RegisterTables({ register, onOpenSession }: {
  register: EngagementRegister;
  onOpenSession: OpenMeeting;
}) {
  const kinds = kindsOf(register);
  // A new object asks again, for the same record too.
  const [asked, setAsked] = useState<{ kind: string; id: string } | null>(null);
  const kind = kinds.find((k) => k.id === asked?.kind);
  const open = kind?.rows.find((r) => r.id === asked?.id);

  return (
    <>
      <Tabs
        ariaLabel="Register"
        onChange={() => setAsked(null)}
        tabs={kinds.map((k) => ({
          id: k.id,
          label: k.open === undefined ? `${k.label} (${k.rows.length})` : `${k.label} (${k.open} open)`,
          content: (
            <DataTable<Row>
              id={`engagement-${k.id}`}
              section
              title={k.label}
              noun={k.noun}
              items={k.rows}
              rowId={(r) => r.id}
              activeId={asked?.id}
              empty={k.empty}
              plainWhenShort
              searchPlaceholder={`Find a ${k.noun[0]}`}
              searchText={(r) => [k.text, "status", ...k.fields.map((f) => f.key)]
                .map((f) => text(r, f)).concat(r.occurrences.map((o) => o.display_name)).join(" ")}
              columns={columnsOf(k, (id) => setAsked({ kind: k.id, id }))}
            />
          ),
        }))}
      />
      {kind && open && (
        <SidePanel title={text(open, kind.text)} request={asked} onClose={() => setAsked(null)}>
          <SpaceBetween size="l">
            <KeyValuePairs
              items={[
                ...(kind.open === undefined ? [] : [{ label: "Status", value: <StatusBadge of={open} /> }]),
                ...kind.fields.filter((f) => text(open, f.key))
                  .map((f) => ({ label: f.label, value: f.show?.(open) ?? text(open, f.key) })),
                ...(open.source === "notes" ? [{ label: "Found in", value: "The notes" }] : []),
                {
                  label: open.occurrences.length === 1 ? "Raised in" : `Raised in ${open.occurrences.length} meetings`,
                  value: (
                    <SpaceBetween size="xxs">
                      {[...open.occurrences].reverse().map((o, i) => (
                        <div key={i}>
                          <Link
                            href="#"
                            onFollow={(e) => { e.preventDefault(); onOpenSession(o.session_id); }}
                          >
                            {o.display_name || o.session_id}
                          </Link>
                          {", "}{day(o.at)}
                        </div>
                      ))}
                    </SpaceBetween>
                  ),
                },
              ]}
            />
          </SpaceBetween>
        </SidePanel>
      )}
    </>
  );
}

function columnsOf(k: Kind, ask: (id: string) => void): Column<Row>[] {
  return [
    {
      id: "text",
      header: said(k.noun[0]),
      isRowHeader: true,
      sortingField: k.text,
      minWidth: 240,
      cell: (r) => (
        <>
          <Link href="#" onFollow={(e) => { e.preventDefault(); ask(r.id); }}>{text(r, k.text) || "-"}</Link>
          {r.source === "notes" && <>{" "}<Badge>Notes</Badge></>}
        </>
      ),
    },
    ...k.fields.filter((f) => f.column).map((f) => ({
      id: f.key,
      header: f.label,
      sortingField: f.key,
      minWidth: 130,
      brief: (r: Row) => text(r, f.key) && `${f.label.toLowerCase()}: ${f.show?.(r) ?? text(r, f.key)}`,
      cell: (r: Row) => (text(r, f.key) ? f.show?.(r) ?? text(r, f.key) : "-"),
    })),
    ...(k.open === undefined ? [] : [{
      id: "status", header: "Status", rank: 2, sortingField: "status", cell: (r: Row) => <StatusBadge of={r} />,
    }]),
    { id: "meetings", header: "Meetings", sortingComparator: byMeetings, brief: (r) => counted(r.occurrences.length, ["meeting", "meetings"]), cell: (r) => r.occurrences.length },
    { id: "last", header: "Last raised", sortingComparator: byRaised, brief: (r) => `last raised ${day(lastRaised(r))}`, cell: (r) => day(lastRaised(r)) },
  ];
}
