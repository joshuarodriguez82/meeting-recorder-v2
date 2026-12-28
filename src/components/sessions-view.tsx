"use client";

import { useEffect, useMemo, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ButtonDropdown from "@cloudscape-design/components/button-dropdown";
import Input from "@cloudscape-design/components/input";
import Link from "@cloudscape-design/components/link";
import Modal from "@cloudscape-design/components/modal";
import Select, { type SelectProps } from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, formatDuration, type SessionSummary } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { groupImportFiles, isImportable, isTranscript, type ImportItem } from "@/lib/media-import";
import {
  dateRank, finalizeNote, isFinalizing, isWaiting, justImported,
  meetingProgress, problemLabels,
} from "@/lib/meeting-state";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { DataTable } from "@/components/common/data-table";
import { FolderCheck } from "@/components/sessions/folder-check";
import { Status } from "@/components/common/status";
import { ImportDialog, noticeRejected } from "@/components/sessions/import-dialog";

interface Props {
  sessions: SessionSummary[];
  clients: string[];
  projectsByClient: Record<string, string[]>;
  /** The meeting whose details are open. */
  openId: string | null;
  onReload: () => void;
  onOpenSession: OpenMeeting;
  onDeleted: (id: string) => void;
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

type Show = "waiting" | "problems";
const ALL: SelectProps.Option = { value: "", label: "Every meeting" };
const SHOW: SelectProps.Option[] = [
  ALL,
  { value: "waiting" satisfies Show, label: "Not processed" },
  { value: "problems" satisfies Show, label: "With a problem" },
];
const ALL_CLIENTS: SelectProps.Option = { value: "", label: "Every client" };

const hasProblem = (s: SessionSummary) => problemLabels(s).length > 0;

// The same function each time: the table knows its sorted column by it.
const byDate = (a: SessionSummary, b: SessionSummary) => {
  const now = Date.now();
  return dateRank(a, now) - dateRank(b, now);
};

const byProgress = (a: SessionSummary, b: SessionSummary) =>
  meetingProgress(a).text.localeCompare(meetingProgress(b).text);

/** Files dropped on the window. The desktop webview gives their paths,
 *  and only through its own event. */
function useDroppedFiles(onDrop: (paths: string[]) => void): boolean {
  const [dragging, setDragging] = useState(false);
  useEffect(() => {
    let off: (() => void) | undefined;
    let cancelled = false;
    void (async () => {
      try {
        const { getCurrentWebview } = await import("@tauri-apps/api/webview");
        const stop = await getCurrentWebview().onDragDropEvent(({ payload }) => {
          setDragging(payload.type === "enter" || payload.type === "over");
          if (payload.type === "drop" && payload.paths?.length) onDrop(payload.paths);
        });
        if (cancelled) stop();
        else off = stop;
      } catch {
        // Not in the desktop app. Adding files and pasting a path work.
      }
    })();
    return () => { cancelled = true; off?.(); };
  }, [onDrop]);
  return dragging;
}

export function SessionsView({
  sessions, clients, projectsByClient, openId, onReload, onOpenSession, onDeleted,
}: Props) {
  const [show, setShow] = useState<SelectProps.Option>(ALL);
  const [client, setClient] = useState<SelectProps.Option>(ALL_CLIENTS);
  const [bulk, setBulk] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [items, setItems] = useState<ImportItem[]>([]);
  const [renaming, setRenaming] = useState<SessionSummary | null>(null);

  const drop = useMemo(() => (paths: string[]) => {
    noticeRejected(paths);
    if (paths.some((p) => isImportable(p) || isTranscript(p))) {
      setItems((prev) => groupImportFiles(paths, prev).items);
      setImportOpen(true);
    }
  }, []);
  const dragging = useDroppedFiles(drop);

  // What is going on ends by itself, so keep looking until it has.
  const active = sessions.some((s) => s.processing_now || isFinalizing(s));
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(onReload, 8000);
    return () => clearInterval(timer);
  }, [active, onReload]);

  const waiting = sessions.filter(isWaiting);
  const rows = sessions.filter((s) =>
    (!client.value || s.client.trim().toLowerCase() === client.value)
    && (show.value !== "waiting" || isWaiting(s))
    && (show.value !== "problems" || hasProblem(s)));
  const used = new Set(sessions.map((s) => s.client.trim().toLowerCase()));

  const processAll = async () => {
    if (!(await confirmDialog(
      `Process ${waiting.length} meeting${waiting.length === 1 ? "" : "s"}?`,
      { title: "Process waiting meetings", kind: "info" }))) return;
    let failed = 0;
    for (const [i, s] of waiting.entries()) {
      setBulk(`Processing ${i + 1} of ${waiting.length}`);
      try {
        await api.processSession(s.session_id);
      } catch (e) {
        failed += 1;
        console.error(`Could not process ${s.session_id}`, e);
      }
    }
    setBulk(null);
    const done = waiting.length - failed;
    if (failed) toast.warning(`${done} processed, ${failed} failed`);
    else toast.success(`${done} processed`);
    onReload();
  };

  const remove = async (s: SessionSummary) => {
    if (!(await confirmDialog(
      `Delete "${s.display_name}"? Its audio and transcript are deleted too.`,
      { title: "Delete meeting" }))) return;
    try {
      await api.deleteSession(s.session_id);
      toast.success("Meeting deleted");
      onDeleted(s.session_id);
      onReload();
    } catch (e) {
      toast.error(`The meeting was not deleted: ${message(e)}`);
    }
  };

  // eslint-disable-next-line react-hooks/purity -- the time so far, redrawn by each reload
  const now = Date.now();
  // Being saved is said in full: it is what someone waits for.
  const notesOf = (s: SessionSummary) =>
    [isFinalizing(s) ? finalizeNote(s, now) : null, ...problemLabels(s)].filter((n) => n !== null);

  return (
    <>
      <FolderCheck>
        <DataTable<SessionSummary>
          id="sessions"
          title="Sessions"
          description={navView("sessions")?.description}
          noun={["meeting", "meetings"]}
          items={rows}
          total={sessions.length}
          rowId={(s) => s.session_id}
          empty="No meetings yet. Record one, or import a recording."
          activeId={openId}
          searchPlaceholder="Find a meeting"
          searchText={(s) => [s.display_name, s.client, s.project].join(" ")}
          filterKey={[show.value, client.value].filter(Boolean).join("|")}
          onClearFilters={() => { setShow(ALL); setClient(ALL_CLIENTS); }}
          filters={(
            <SpaceBetween direction="horizontal" size="xs">
              <Select
                ariaLabel="Show"
                selectedOption={show}
                options={SHOW}
                onChange={({ detail }) => setShow(detail.selectedOption)}
              />
              <Select
                ariaLabel="Client"
                selectedOption={client}
                options={[ALL_CLIENTS, ...clients
                  .filter((c) => used.has(c.toLowerCase()))
                  .map((c) => ({ value: c.toLowerCase(), label: c }))]}
                filteringType={clients.length > 10 ? "auto" : "none"}
                onChange={({ detail }) => setClient(detail.selectedOption)}
              />
            </SpaceBetween>
          )}
          actions={(
            <SpaceBetween direction="horizontal" size="xs">
              <Button
                iconName="folder"
                onClick={() => void api.openFolder({ kind: "recordings" })
                  .catch((e) => toast.error(`The folder could not be opened: ${message(e)}`))}
              >
                Open folder
              </Button>
              <Button iconName="upload" onClick={() => setImportOpen(true)}>Import</Button>
              {(waiting.length > 0 || bulk) && (
                <Button
                  variant="primary"
                  loading={!!bulk}
                  loadingText={bulk ?? undefined}
                  onClick={() => void processAll()}
                >
                  {bulk ?? `Process ${waiting.length} waiting`}
                </Button>
              )}
            </SpaceBetween>
          )}
          defaultSort={{ columnId: "date", descending: true }}
          columns={[
            {
              id: "name",
              header: "Meeting",
              isRowHeader: true,
              sortingField: "display_name",
              minWidth: 210,
              cell: (s) => (
                <SpaceBetween size="xxs">
                  <Link
                    href="#"
                    onFollow={(e) => { e.preventDefault(); onOpenSession(s.session_id); }}
                  >
                    {s.display_name}
                  </Link>
                  {justImported(s, now) && <Badge color="blue">Just imported</Badge>}
                  {notesOf(s).map((n) => (
                    <Status key={n.text} type={n.type}>{n.text}</Status>
                  ))}
                </SpaceBetween>
              ),
            },
            {
              id: "date",
              header: "Date",
              sortingComparator: byDate,
              minWidth: 165,
              rank: 1,
              cell: (s) => shortDate(s.started_at),
            },
            {
              id: "duration",
              header: "Length",
              sortingField: "duration_s",
              cell: (s) => formatDuration(s.duration_s),
            },
            { id: "client", header: "Client", sortingField: "client", minWidth: 130, cell: (s) => s.client || "-" },
            { id: "project", header: "Project", sortingField: "project", minWidth: 130, cell: (s) => s.project || "-" },
            {
              id: "progress",
              header: "Progress",
              minWidth: 165,
              rank: 2,
              sortingComparator: byProgress,
              cell: (s) => {
                const p = meetingProgress(s);
                return <Status type={p.type}>{p.text}</Status>;
              },
            },
            {
              id: "actions",
              header: "Actions",
              width: 95,
              cell: (s) => (
                <ButtonDropdown
                  variant="inline-icon"
                  expandToViewport
                  ariaLabel={`Actions for ${s.display_name}`}
                  items={[
                    { id: "rename", text: "Rename", iconName: "edit" },
                    { id: "delete", text: "Delete", iconName: "remove" },
                  ]}
                  onItemClick={({ detail }) =>
                    (detail.id === "rename" ? setRenaming(s) : void remove(s))}
                />
              ),
            },
          ]}
        />
      </FolderCheck>

      {renaming && (
        <RenameDialog
          meeting={renaming}
          onClose={() => setRenaming(null)}
          onRenamed={onReload}
        />
      )}
      <ImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        clients={clients}
        projectsByClient={projectsByClient}
        items={items}
        setItems={setItems}
        onImported={(ids) => {
          onReload();
          // One: open it. More: they are at the top of the list.
          if (ids.length === 1) onOpenSession(ids[0]);
        }}
      />
      {dragging && (
        <div className="drop-here">
          <div>
            <Box variant="h3">Drop to import</Box>
            <Box>Videos, audio, and Teams or Zoom transcripts</Box>
          </div>
        </div>
      )}
    </>
  );
}

function RenameDialog({ meeting, onClose, onRenamed }: {
  meeting: SessionSummary;
  onClose: () => void;
  onRenamed: () => void;
}) {
  const [name, setName] = useState(meeting.display_name);
  const [busy, setBusy] = useState(false);
  const next = name.trim();
  const save = async () => {
    if (!next || busy) return;
    if (next === meeting.display_name) { onClose(); return; }
    setBusy(true);
    try {
      await api.patchSession(meeting.session_id, { display_name: next });
      toast.success("Renamed");
      onRenamed();
      onClose();
    } catch (e) {
      toast.error(`The meeting was not renamed: ${message(e)}`);
      setBusy(false);
    }
  };
  return (
    <Modal
      visible
      header="Rename meeting"
      onDismiss={onClose}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} disabled={!next} onClick={() => void save()}>
            Rename
          </Button>
          <Button onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <Input
        autoFocus
        value={name}
        ariaLabel="Meeting name"
        autoComplete={false}
        onChange={({ detail }) => setName(detail.value)}
        onKeyDown={({ detail }) => { if (detail.key === "Enter") void save(); }}
      />
    </Modal>
  );
}
