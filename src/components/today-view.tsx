"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type BriefingAgendaItem, type DailyBriefing } from "@/lib/api";
import { said } from "@/lib/engagement";
import { toast } from "@/lib/notify";
import { useRecordingStatus } from "@/lib/recording-status";
import { useNow } from "@/lib/use-now";
import { useOnReturn } from "@/lib/use-on-return";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";
import { ImportDialog } from "@/components/today/import-dialog";

/**
 * The briefing that was read last. The page is made anew on every visit,
 * and without this a day that is safely on disk looked lost while the
 * backend was slow or starting again.
 */
let kept: DailyBriefing | null = null;

const RETRY_MS = 5_000;

const greeting = (hour: number) =>
  `Good ${hour < 12 ? "morning" : hour < 18 ? "afternoon" : "evening"}`;
const clockTime = (at: Date) => at.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

/** The day at a glance, from the briefing the Chrome extension sends or
 *  one that is pasted. */
export function TodayView({ onNavigate }: { onNavigate: (view: string) => void }) {
  const [briefing, setBriefing] = useState<DailyBriefing | null>(kept);
  const [state, setState] = useState<"loading" | "read" | "failed">(kept ? "read" : "loading");
  const [importing, setImporting] = useState(false);
  const now = useNow();

  const show = useCallback((b: DailyBriefing | null) => {
    kept = b;
    setBriefing(b);
    setState("read");
  }, []);
  // {} is a day without a briefing. One that is there and cannot be read
  // is an error, and is not to look the same.
  const load = useCallback(() => api.getTodayBriefing()
    .then((b) => show("date" in b ? b as DailyBriefing : null))
    .catch(() => setState("failed")), [show]);
  useEffect(() => { void load(); }, [load]);
  useOnReturn(() => void load());
  useEffect(() => {
    if (state !== "failed") return;
    const id = setInterval(() => void load(), RETRY_MS);
    return () => clearInterval(id);
  }, [state, load]);

  const tick = async (id: string, done: boolean) => {
    if (!briefing) return;
    const put = (done_at: string | null) => setBriefing((b) => b && {
      ...b, needs_response: b.needs_response.map((a) => (a.id === id ? { ...a, done_at } : a)),
    });
    const before = briefing.needs_response.find((a) => a.id === id)?.done_at ?? null;
    put(done ? new Date().toISOString() : null);
    try {
      show(await api.setBriefingActionDone(briefing.date, id, done));
    } catch (e) {
      put(before);
      toast.error("It was not saved", { description: e instanceof Error ? e.message : String(e) });
    }
  };

  const day = now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  const from = briefing?.imported_at && clockTime(new Date(briefing.imported_at));
  return (
    <ContentLayout
      header={(
        <Header
          variant="h1"
          description={`${day}${from ? `. Briefing from ${from}` : ""}`}
          actions={<Button iconName="refresh" ariaLabel="Refresh" onClick={() => void load()} />}
        >
          {greeting(now.getHours())}
        </Header>
      )}
    >
      <SpaceBetween size="l">
        {state === "loading" && <Status type="loading">Reading today&apos;s briefing</Status>}
        {state === "failed" && (
          <Alerted type="warning" header="Today's briefing could not be read just now">
            It is still saved. The app tries again every few seconds.
          </Alerted>
        )}
        {state === "read" && !briefing && (
          <Container>
            <Box textAlign="center" padding="l">
              <SpaceBetween size="s">
                <Box variant="h3">No briefing for today yet</Box>
                <Box color="text-body-secondary">
                  The Chrome extension sends one with each capture. You can
                  also paste one, from Microsoft 365 Copilot for example.
                </Box>
                <Button onClick={() => setImporting(true)}>Import briefing</Button>
              </SpaceBetween>
            </Box>
          </Container>
        )}
        {briefing && <Briefing briefing={briefing} now={now} onTick={tick} onNavigate={onNavigate} />}
      </SpaceBetween>
      {importing && (
        <ImportDialog
          onDone={(b) => { show(b); setImporting(false); }}
          onClose={() => setImporting(false)}
        />
      )}
    </ContentLayout>
  );
}

function Briefing({ briefing: b, now, onTick, onNavigate }: {
  briefing: DailyBriefing;
  now: Date;
  onTick: (id: string, done: boolean) => Promise<void>;
  onNavigate: (view: string) => void;
}) {
  // What is done goes last, and each half stays in its order.
  const waiting = useMemo(() => [
    ...b.needs_response.filter((a) => !a.done_at), ...b.needs_response.filter((a) => a.done_at),
  ], [b]);
  const done = waiting.filter((a) => a.done_at).length;
  const open = waiting.length - done;
  return (
    <SpaceBetween size="l">
      <div className="field-grid">
        <Container header={<Header variant="h2">Top priority</Header>} fitHeight>
          {b.top_priority ? (
            <SpaceBetween size="xs">
              <Box fontWeight="bold">{b.top_priority.title}</Box>
              {b.top_priority.detail && <div>{b.top_priority.detail}</div>}
              {b.top_priority.why && (
                <Box color="text-body-secondary">Why today: {b.top_priority.why}</Box>
              )}
            </SpaceBetween>
          ) : <Box color="text-body-secondary">The briefing names none.</Box>}
        </Container>
        <RightNow agenda={b.agenda} now={now} onRecord={() => onNavigate("record")} />
      </div>
      <DataTable
        id="today-waiting"
        section
        title="Needs your response"
        description={waiting.length ? `${open} open${done ? `, ${done} done` : ""}` : undefined}
        noun={["item", "items"]}
        items={waiting}
        rowId={(a) => a.id}
        plainWhenShort
        empty="Nobody waits for an answer from you."
        columns={[
          {
            id: "title",
            header: "What",
            isRowHeader: true,
            minWidth: 260,
            cell: (a) => (
              <Checkbox
                checked={!!a.done_at}
                description={a.detail}
                onChange={({ detail }) => void onTick(a.id, detail.checked)}
              >
                {a.title}
              </Checkbox>
            ),
          },
          { id: "who", header: "From", whole: true, cell: (a) => a.who || "-" },
          { id: "due", header: "Due", whole: true, brief: (a) => a.due && `Due ${a.due}`, cell: (a) => a.due || "-" },
          { id: "source", header: "Where", cell: (a) => a.source || "-" },
        ]}
      />
      {b.agenda.length > 0 && <Agenda agenda={b.agenda} />}
      <div className="field-grid">
        {b.schedule_notes.length > 0 && (
          <Container header={<Header variant="h2">Schedule notes</Header>} fitHeight>
            <ul className="plain-list">{b.schedule_notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
          </Container>
        )}
        {b.fyi.length > 0 && (
          <Container header={<Header variant="h2">Good to know</Header>} fitHeight>
            <SpaceBetween size="s">
              {b.fyi.map((f) => (
                <div key={f.id}>
                  <Box fontWeight="bold">
                    {f.title}{f.category && <>{" "}<Badge>{said(f.category)}</Badge></>}
                  </Box>
                  {f.detail && <div>{f.detail}</div>}
                </div>
              ))}
            </SpaceBetween>
          </Container>
        )}
      </div>
    </SpaceBetween>
  );
}

/** Not over yet, as far as the briefing knows when it ends. */
const ahead = (m: BriefingAgendaItem, now: Date) =>
  (m.status === "now" || m.status === "scheduled")
  && !(m.end_iso && Date.parse(m.end_iso) < now.getTime());

function RightNow({ agenda, now, onRecord }: {
  agenda: BriefingAgendaItem[]; now: Date; onRecord: () => void;
}) {
  const { status } = useRecordingStatus();
  const next = agenda.find((m) => ahead(m, now));
  return (
    <Container header={<Header variant="h2">Right now</Header>} fitHeight>
      {status?.is_recording ? (
        <SpaceBetween size="xs">
          <Status type="in-progress">Recording</Status>
          <div>{status.auto_record_subject || status.current_status || "Untitled meeting"}</div>
          <Button onClick={onRecord}>Open Record</Button>
        </SpaceBetween>
      ) : next ? (
        <SpaceBetween size="xs">
          <Box color="text-body-secondary">Next up</Box>
          <Box fontWeight="bold">{next.title}</Box>
          <div>{[next.time, next.duration].filter(Boolean).join(", ")}</div>
        </SpaceBetween>
      ) : <Box color="text-body-secondary">Nothing more on the calendar.</Box>}
    </Container>
  );
}

function Agenda({ agenda }: { agenda: BriefingAgendaItem[] }) {
  return (
    <DataTable
      id="today-agenda"
      section
      title="Agenda"
      noun={["meeting", "meetings"]}
      items={agenda}
      rowId={(m) => m.id}
      plainWhenShort
      empty="No meetings today."
      columns={[
        {
          id: "time",
          header: "Time",
          cell: (m) => (
            <>
              {m.time || "-"}
              {m.duration && <Box variant="small" display="block">{m.duration}</Box>}
            </>
          ),
        },
        {
          id: "title",
          header: "Meeting",
          isRowHeader: true,
          minWidth: 240,
          cell: (m) => (
            <>
              {m.status === "cancelled" ? <s>{m.title}</s> : m.title}
              {m.status === "cancelled" && <>{" "}<Badge color="red">Cancelled</Badge></>}
              {m.status === "now" && <>{" "}<Badge color="green">Now</Badge></>}
              {m.notes && <Box variant="small" display="block">{m.notes}</Box>}
            </>
          ),
        },
        { id: "type", header: "Type", cell: (m) => said(m.meeting_type) || "-" },
        { id: "role", header: "Your role", cell: (m) => said(m.role) || "-" },
        { id: "client", header: "Client", cell: (m) => m.client || "-" },
      ]}
    />
  );
}
