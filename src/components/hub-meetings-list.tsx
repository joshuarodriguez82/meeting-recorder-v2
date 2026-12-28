"use client";

import { useState, type ReactNode } from "react";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { api, type SessionSummary } from "@/lib/api";
import { reasonOf } from "@/lib/hub-form";
import type { HubMeetings } from "@/lib/hub-meetings";
import { toast } from "@/lib/notify";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const SHOWN = 5;
const count = (n: number) => `${n} meeting${n === 1 ? "" : "s"}`;

/**
 * Meetings the Context Hub does not have, or not complete: those without
 * a client, and those whose record says "SPEAKER_03" for a person. Each
 * can be put right from here. The backend sends the meeting (or corrects
 * its record) by itself after either change.
 */
export function HubMeetingsList({ meetings, clients, onOpenSession, onChanged }: {
  meetings: HubMeetings;
  clients: string[];
  onOpenSession?: OpenMeeting;
  onChanged?: () => void;
}) {
  const { noClient, unnamed } = meetings;
  return (
    <>
      <Section
        title={`Not sent: ${count(noClient.length)} without a client`}
        items={noClient}
        row={(s) => <NoClientRow key={s.session_id} session={s} onChanged={onChanged} />}
      />
      <datalist id="hub-clients">
        {clients.map((c) => <option key={c} value={c} />)}
      </datalist>
      <Section
        title={`${count(unnamed.length)} with speakers who have no name yet`}
        note="Name them and the record on the hub is corrected."
        items={unnamed}
        row={({ session: s, count: n }) => (
          <li key={s.session_id} className="flex items-center gap-2">
            <Title session={s} />
            <span className="shrink-0 text-xs text-muted-foreground">
              {n} unnamed
            </span>
            <Button
              size="sm" variant="outline"
              onClick={() => onOpenSession?.(s.session_id, "speakers")}
            >
              Name speakers
            </Button>
          </li>
        )}
      />
    </>
  );
}

function Section<T>({ title, note, items, row }: {
  title: string;
  note?: string;
  items: T[];
  row: (item: T) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  if (!items.length) return null;
  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      <p className="font-medium">{title}</p>
      {note && <p className="text-xs text-muted-foreground">{note}</p>}
      <ul className="max-h-80 space-y-2 overflow-y-auto">
        {(all ? items : items.slice(0, SHOWN)).map(row)}
      </ul>
      {items.length > SHOWN && (
        <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </Button>
      )}
    </div>
  );
}

function Title({ session }: { session: SessionSummary }) {
  return (
    <span className="min-w-0 flex-1 truncate" title={session.display_name}>
      {session.display_name}
      <span className="ml-2 text-xs text-muted-foreground">
        {new Date(session.started_at).toLocaleDateString()}
      </span>
    </span>
  );
}

function NoClientRow({ session, onChanged }: {
  session: SessionSummary;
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
    <li className="flex items-center gap-2">
      <Title session={session} />
      <Input
        className="h-8 w-40 shrink-0"
        list="hub-clients"
        placeholder="Client"
        aria-label={`Client for ${session.display_name}`}
        value={client}
        onChange={(e) => setClient(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") void assign(); }}
      />
      <Button size="sm" variant="outline" onClick={assign} disabled={busy || !client.trim()}>
        Assign
      </Button>
    </li>
  );
}
