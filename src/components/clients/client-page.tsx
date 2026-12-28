"use client";

import { useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import BreadcrumbGroup from "@cloudscape-design/components/breadcrumb-group";
import Button from "@cloudscape-design/components/button";
import ButtonDropdown from "@cloudscape-design/components/button-dropdown";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Link from "@cloudscape-design/components/link";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Tabs from "@cloudscape-design/components/tabs";
import { api, formatDuration, type SessionSummary } from "@/lib/api";
import { pluralMeetings } from "@/lib/client-admin";
import { meetingsOf } from "@/lib/client-roster";
import { parseDecisions } from "@/lib/decisions";
import type { Column } from "@/lib/fit-columns";
import { followUpId, type FollowUp } from "@/lib/follow-ups";
import { meetingProgress } from "@/lib/meeting-state";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { DataTable } from "@/components/common/data-table";
import { Status } from "@/components/common/status";
import { DeleteDialog } from "@/components/clients/delete-dialog";
import { DesignatedFolder } from "@/components/clients/designated-folder";
import { KnowledgeFolder } from "@/components/clients/knowledge-folder";
import { NameDialog, RenameDialog } from "@/components/clients/name-dialog";
import { SuggestMeetings, TagToClient, TagToProject } from "@/components/clients/tag-meetings";
import type { ClientConfig } from "@/components/clients/use-client-configs";

interface Decision {
  id: string;
  title: string;
  decided: string;
  meeting: string;
  sessionId: string;
  startedAt: string;
}

interface Project {
  name: string;
  meetings: number;
  seconds: number;
  latest: string;
}

type Dialog =
  | { kind: "tag" | "suggest" | "rename" | "delete" | "new-project" }
  | { kind: "tag-project" | "rename-project" | "delete-project"; project: string };

interface Props {
  client: string;
  /** Every client's name, this one too. */
  clients: string[];
  config: ClientConfig;
  sessions: SessionSummary[];
  /** Null while they are read. */
  followUps: FollowUp[] | null;
  /** Projects made here that have no meeting yet. */
  newProjects: string[];
  /** Start with choosing its meetings, as for a client just made. */
  startTagging: boolean;
  onNewProject: (name: string) => void;
  onConfig: (changes: Partial<ClientConfig>) => void;
  onOpenSession: OpenMeeting;
  onReload: () => void;
  onBack: () => void;
  onRenamed: (name: string) => void;
  onDeleted: () => void;
}

/** One client: its meetings and what came out of them, its projects and
 *  its folders. */
export function ClientPage({
  client, clients, config, sessions, followUps, newProjects, startTagging,
  onNewProject, onConfig, onOpenSession, onReload, onBack, onRenamed, onDeleted,
}: Props) {
  const [tab, setTab] = useState("meetings");
  const [project, setProject] = useState("");
  const [dialog, setDialog] = useState<Dialog | null>(startTagging ? { kind: "tag" } : null);
  const close = () => setDialog(null);

  const all = useMemo(() => meetingsOf(client, sessions), [client, sessions]);
  const projects = useMemo(() => {
    const names = new Set([...all.map((s) => s.project).filter(Boolean), ...newProjects]);
    return [...names].sort((a, b) => a.localeCompare(b)).map((name): Project => {
      const mine = all.filter((s) => s.project === name);
      return {
        name,
        meetings: mine.length,
        seconds: mine.reduce((sum, s) => sum + s.duration_s, 0),
        latest: mine.reduce((at, s) => (s.started_at > at ? s.started_at : at), ""),
      };
    });
  }, [all, newProjects]);

  // A project that is gone, such as after a rename, no longer narrows.
  const only = projects.some((p) => p.name === project) ? project : "";
  const shown = useMemo(() => (only ? all.filter((s) => s.project === only) : all), [all, only]);
  const actions = useMemo(() => {
    const ids = new Set(shown.map((s) => s.session_id));
    return (followUps ?? []).filter((f) => !f.done && ids.has(f.sessionId));
  }, [followUps, shown]);
  const decisions = useMemo(() => shown.flatMap((s) =>
    parseDecisions(s.decisions).map((d, i): Decision => ({
      id: `${s.session_id}|${i}`, title: d.title, decided: d.decided,
      meeting: s.display_name, sessionId: s.session_id, startedAt: s.started_at ?? "",
    }))), [shown]);

  const count = (label: string, n: number | null) => (n === null ? label : `${label} (${n})`);
  const seconds = all.reduce((sum, s) => sum + s.duration_s, 0);
  const showProject = (name: string) => { setProject(name); setTab("meetings"); };

  const meetingLink = (id: string, name: string, at?: Parameters<OpenMeeting>[1]) => (
    <Link href="#" onFollow={(e) => { e.preventDefault(); onOpenSession(id, at); }}>{name}</Link>
  );
  const meetingColumns: Column<SessionSummary>[] = [
    {
      id: "name", header: "Meeting", isRowHeader: true, sortingField: "display_name", minWidth: 210,
      cell: (s) => meetingLink(s.session_id, s.display_name),
    },
    { id: "date", header: "Date", sortingField: "started_at", minWidth: 165, rank: 1, cell: (s) => shortDate(s.started_at) },
    { id: "length", header: "Length", sortingField: "duration_s", cell: (s) => formatDuration(s.duration_s) },
    { id: "project", header: "Project", sortingField: "project", minWidth: 130, cell: (s) => s.project || "-" },
    {
      id: "progress", header: "Progress", minWidth: 165, rank: 2,
      cell: (s) => {
        const p = meetingProgress(s);
        return <Status type={p.type}>{p.text}</Status>;
      },
    },
  ];
  const actionColumns: Column<FollowUp>[] = [
    {
      id: "description", header: "Action", isRowHeader: true, whole: true, sortingField: "description", minWidth: 240,
      cell: (f) => f.description,
    },
    { id: "owner", header: "Owner", sortingField: "owner", minWidth: 140, rank: 2, cell: (f) => f.owner || "-" },
    { id: "due", header: "Due", sortingField: "due", minWidth: 130, rank: 1, brief: (f) => f.due && `due ${f.due}`, cell: (f) => f.due || "-" },
    {
      id: "meeting", header: "Meeting", sortingField: "meeting", minWidth: 180,
      cell: (f) => meetingLink(f.sessionId, f.meeting, "actions"),
    },
    { id: "date", header: "Date", sortingField: "startedAt", minWidth: 165, cell: (f) => shortDate(f.startedAt) },
  ];
  const decisionColumns: Column<Decision>[] = [
    {
      id: "title", header: "Decision", isRowHeader: true, sortingField: "title", minWidth: 260,
      cell: (d) => (
        <>
          {d.title}
          {d.decided && <Box variant="small" display="block">{d.decided}</Box>}
        </>
      ),
    },
    {
      id: "meeting", header: "Meeting", sortingField: "meeting", minWidth: 180,
      cell: (d) => meetingLink(d.sessionId, d.meeting, "decisions"),
    },
    { id: "date", header: "Date", sortingField: "startedAt", minWidth: 165, cell: (d) => shortDate(d.startedAt) },
  ];
  const projectColumns: Column<Project>[] = [
    {
      id: "name", header: "Project", isRowHeader: true, sortingField: "name", minWidth: 200,
      cell: (p) => (
        <Link href="#" onFollow={(e) => { e.preventDefault(); showProject(p.name); }}>{p.name}</Link>
      ),
    },
    { id: "meetings", header: "Meetings", sortingField: "meetings", cell: (p) => p.meetings },
    { id: "seconds", header: "Recorded", sortingField: "seconds", brief: (p) => `${formatDuration(p.seconds)} recorded`, cell: (p) => formatDuration(p.seconds) },
    { id: "latest", header: "Last meeting", sortingField: "latest", minWidth: 165, rank: 1, brief: (p) => `last ${shortDate(p.latest)}`, cell: (p) => shortDate(p.latest) },
    {
      id: "actions", header: "Actions", width: 95,
      cell: (p) => (
        <ButtonDropdown
          variant="inline-icon"
          expandToViewport
          ariaLabel={`Actions for ${p.name}`}
          items={[
            { id: "tag-project", text: "Tag meetings" },
            // One without meetings is only a name on this screen so far.
            { id: "rename-project", text: "Rename", disabled: !p.meetings },
            { id: "delete-project", text: "Delete", disabled: !p.meetings },
          ]}
          onItemClick={({ detail }) => setDialog({
            kind: detail.id as "tag-project" | "rename-project" | "delete-project", project: p.name,
          })}
        />
      ),
    },
  ];

  return (
    <SpaceBetween size="l">
      <SpaceBetween size="xs">
        <BreadcrumbGroup
          items={[{ text: "Clients", href: "#clients" }, { text: client, href: "#" }]}
          onFollow={(e) => {
            e.preventDefault();
            if (e.detail.href === "#clients") onBack();
          }}
        />
        <Header
          variant="h1"
          description={`${pluralMeetings(all.length)}, ${formatDuration(seconds)} recorded`}
          actions={(
            <SpaceBetween direction="horizontal" size="xs">
              <ButtonDropdown
                items={[{ id: "rename", text: "Rename or merge" }, { id: "delete", text: "Delete" }]}
                onItemClick={({ detail }) => setDialog({ kind: detail.id as "rename" | "delete" })}
              >
                Actions
              </ButtonDropdown>
              <Button iconName="gen-ai" onClick={() => setDialog({ kind: "suggest" })}>
                Suggest meetings
              </Button>
              <Button variant="primary" onClick={() => setDialog({ kind: "tag" })}>Tag meetings</Button>
            </SpaceBetween>
          )}
        >
          {client}
        </Header>
      </SpaceBetween>

      {projects.length > 0 && (
        <div className="narrow-field">
          <FormField label="Project">
            <Select
              selectedOption={{ value: only, label: only || "Every project" }}
              options={[
                { value: "", label: "Every project", labelTag: String(all.length) },
                ...projects.map((p) => ({ value: p.name, label: p.name, labelTag: String(p.meetings) })),
              ]}
              onChange={({ detail }) => setProject(detail.selectedOption.value ?? "")}
              filteringType={projects.length > 10 ? "auto" : "none"}
              expandToViewport
            />
          </FormField>
        </div>
      )}

      <Tabs
        activeTabId={tab}
        onChange={({ detail }) => setTab(detail.activeTabId)}
        ariaLabel={client}
        tabs={[
          {
            id: "meetings",
            label: count("Meetings", shown.length),
            content: (
              <DataTable<SessionSummary>
                id="client-meetings"
                section
                plainWhenShort
                title="Meetings"
                noun={["meeting", "meetings"]}
                items={shown}
                filterKey={only}
                onClearFilters={() => setProject("")}
                total={all.length}
                rowId={(s) => s.session_id}
                columns={meetingColumns}
                defaultSort={{ columnId: "date", descending: true }}
                searchText={(s) => `${s.display_name} ${s.project}`}
                searchPlaceholder="Find a meeting"
                empty={`No meetings are tagged to ${client} yet. Choose Tag meetings above.`}
              />
            ),
          },
          {
            id: "actions",
            label: count("Open actions", followUps && actions.length),
            content: (
              <DataTable<FollowUp>
                id="client-actions"
                section
                plainWhenShort
                title="Open actions"
                noun={["open action", "open actions"]}
                items={actions}
                filterKey={only}
                onClearFilters={() => setProject("")}
                loading={!followUps}
                rowId={followUpId}
                columns={actionColumns}
                defaultSort={{ columnId: "date", descending: true }}
                searchText={(f) => `${f.description} ${f.owner} ${f.due} ${f.meeting}`}
                searchPlaceholder="Find an action"
                empty="Nothing is open. Actions are ticked off in Follow-Ups."
              />
            ),
          },
          {
            id: "decisions",
            label: count("Decisions", decisions.length),
            content: (
              <DataTable<Decision>
                id="client-decisions"
                section
                plainWhenShort
                title="Decisions"
                noun={["decision", "decisions"]}
                items={decisions}
                filterKey={only}
                onClearFilters={() => setProject("")}
                rowId={(d) => d.id}
                columns={decisionColumns}
                defaultSort={{ columnId: "date", descending: true }}
                searchText={(d) => `${d.title} ${d.decided} ${d.meeting}`}
                searchPlaceholder="Find a decision"
                empty="No decisions yet. They are read from each meeting when it is processed."
              />
            ),
          },
          {
            id: "projects",
            label: count("Projects", projects.length),
            content: (
              <DataTable<Project>
                id="client-projects"
                section
                plainWhenShort
                title="Projects"
                description="A project is a label on meetings. It is kept once a meeting has it."
                noun={["project", "projects"]}
                items={projects}
                rowId={(p) => p.name}
                columns={projectColumns}
                searchText={(p) => p.name}
                searchPlaceholder="Find a project"
                actions={<Button onClick={() => setDialog({ kind: "new-project" })}>New project</Button>}
                empty={`${client} has no projects yet.`}
              />
            ),
          },
          {
            id: "folders",
            label: "Folders",
            // A path that is being typed stays when another tab is opened.
            contentRenderStrategy: "lazy",
            content: (
              <SpaceBetween size="l">
                <DesignatedFolder
                  client={client}
                  folder={config.export_folder || ""}
                  onSaved={(export_folder) => onConfig({ export_folder })}
                />
                <KnowledgeFolder
                  client={client}
                  folder={config.knowledge_folder || ""}
                  exportFolder={config.export_folder || ""}
                  onSaved={(knowledge_folder) => onConfig({ knowledge_folder })}
                />
              </SpaceBetween>
            ),
          },
        ]}
      />

      {dialog?.kind === "tag" && (
        <TagToClient client={client} sessions={sessions} onClose={close} onTagged={onReload} />
      )}
      {dialog?.kind === "suggest" && (
        <SuggestMeetings client={client} onClose={close} onTagged={onReload} />
      )}
      {dialog?.kind === "rename" && (
        <RenameDialog
          what="client"
          name={client}
          taken={clients}
          meetings={all.length}
          onClose={close}
          onRename={async (next) => {
            const r = await api.renameClient(client, next);
            const documents = r.documents_rekeyed
              ? ` and ${r.documents_rekeyed} document${r.documents_rekeyed === 1 ? "" : "s"}` : "";
            if (!r.noop) {
              toast.success(`${r.merged ? "Merged into" : "Renamed to"} ${next}. `
                + `${pluralMeetings(r.sessions_retagged)}${documents} moved.`);
            }
            close();
            onRenamed(next);
          }}
        />
      )}
      {dialog?.kind === "delete" && (
        <DeleteDialog
          name={client}
          option={all.length ? {
            label: `Take the client's name off its ${pluralMeetings(all.length)}`,
            description: "Without this it stays in the list, as its meetings keep its name. Only its folder settings go.",
          } : undefined}
          onClose={close}
          onDelete={async (untag) => {
            const r = await api.deleteClient(client, untag);
            toast.success(untag
              ? `Deleted ${client}. ${pluralMeetings(r.sessions_untagged)} kept, without a client.`
              : all.length ? `Deleted the settings of ${client}. Its meetings keep its name.`
                : `Deleted ${client}`);
            onDeleted();
          }}
        >
          A client is a name and its folder settings.
        </DeleteDialog>
      )}
      {dialog?.kind === "new-project" && (
        <NameDialog
          title={`New project of ${client}`}
          label="Project name"
          placeholder="e.g. Phone system pilot"
          button={() => "Create"}
          note={() => "Next, choose its meetings."}
          onClose={close}
          onDone={async (name) => {
            onNewProject(name);
            setDialog({ kind: "tag-project", project: name });
          }}
        />
      )}
      {dialog?.kind === "tag-project" && (
        <TagToProject
          client={client} project={dialog.project} sessions={sessions} onClose={close} onTagged={onReload}
        />
      )}
      {dialog?.kind === "rename-project" && (
        <RenameDialog
          what="project"
          name={dialog.project}
          taken={projects.map((p) => p.name)}
          meetings={projects.find((p) => p.name === dialog.project)?.meetings ?? 0}
          onClose={close}
          onRename={async (next, merge) => {
            const r = await api.renameProject(client, dialog.project, next);
            toast.success(`${merge ? "Merged into" : "Renamed to"} ${next}. `
              + `${pluralMeetings(r.sessions_retagged)} moved.`);
            if (only === dialog.project) setProject(next);
            close();
            onReload();
          }}
        />
      )}
      {dialog?.kind === "delete-project" && (
        <DeleteDialog
          name={dialog.project}
          onClose={close}
          onDelete={async () => {
            const r = await api.deleteProject(client, dialog.project);
            toast.success(`Deleted ${dialog.project}. ${pluralMeetings(r.sessions_retagged)} kept, without a project.`);
            close();
            onReload();
          }}
        >
          A project is only a label. Its meetings stay with {client}, without a project.
        </DeleteDialog>
      )}
    </SpaceBetween>
  );
}
