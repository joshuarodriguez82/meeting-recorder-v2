"use client";

import { useMemo, useState, useEffect, useCallback } from "react";
import {
  api, formatDuration,
  type SessionSummary, type ClientExportStatus, type ClientKnowledgeStatus,
  type DocumentSkip,
} from "@/lib/api";
import { PortalSyncControls } from "@/components/portal-sync-controls";
import { HubSyncControls } from "@/components/hub-sync-controls";
import { isMerge, pluralMeetings } from "@/lib/client-admin";
import { toast } from "sonner";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter,
} from "@/components/ui/dialog";
import {
  Plus, Sparkles, Loader2, Tag, Pencil, Trash2, FolderKanban, X, FolderOpen,
  Check, BookOpen, RefreshCw, AlertTriangle, ChevronDown, ChevronRight,
} from "lucide-react";

interface Props {
  sessions: SessionSummary[];
  onReload: () => void;
  onOpenSession: (id: string) => void;
}

export function ClientsView({ sessions, onReload, onOpenSession }: Props) {
  // Per-client configs (keyed by normalized name; matches backend).
  const [clientConfigs, setClientConfigs] = useState<Record<string, {
    export_folder: string;
    knowledge_folder?: string;
    display_name?: string;
  }>>({});

  // Clients with ZERO tagged meetings exist only in client_configs.json
  // and reach this view solely through GET /clients/config. Swallowing a
  // failure here therefore doesn't degrade gracefully — it silently
  // erases every empty client from the roster — the 2026-08-07 defect
  // where configured clients were absent from the list with no error
  // shown. The backend deliberately raises 503 when the config
  // is an un-hydrated cloud placeholder; that signal used to be
  // discarded. Same bug class as the Today-tab briefing in v2.19.3:
  // a failed read must never render as "nothing there".
  const [configsFailed, setConfigsFailed] = useState(false);

  const refreshClientConfigs = async () => {
    try {
      const cfgs = await api.getClientConfigs();
      setClientConfigs(cfgs);
      setConfigsFailed(false);
    } catch {
      setConfigsFailed(true);
    }
  };

  useEffect(() => {
    let cancelled = false;
    api.getClientConfigs()
      .then((cfgs) => {
        if (cancelled) return;
        setClientConfigs(cfgs);
        setConfigsFailed(false);
      })
      .catch(() => { if (!cancelled) setConfigsFailed(true); });
    return () => { cancelled = true; };
  }, []);

  // Auto-retry while the config load is failing. The backend restarting
  // (or a Drive file still downloading) is transient; without this the
  // roster stays truncated until the user happens to switch tabs.
  useEffect(() => {
    if (!configsFailed) return;
    const t = setInterval(() => { void refreshClientConfigs(); }, 5000);
    return () => clearInterval(t);
  }, [configsFailed]);

  // Canonical client key. MUST match the backend's
  // ClientConfigService._normalize (strip + lowercase), which is what
  // resolves a session's Designated Folder. Before 2026-08-07 the
  // export path matched case-insensitively while this view compared
  // `s.client === selected` exactly, so a meeting tagged "ZORG"
  // exported into the "Zorg" folder yet never appeared under "Zorg".
  const norm = (v: string | null | undefined) => (v || "").trim().toLowerCase();

  // Client names actually used on sessions, deduped case-insensitively
  // so "ZORG" and "Zorg" can't become two rows for one real client.
  const taggedClients = useMemo(() => {
    const seen = new Map<string, string>();
    for (const raw of sessions.map((s) => s.client).filter(Boolean)) {
      const key = norm(raw);
      const prev = seen.get(key);
      // Prefer a mixed-case spelling over an ALL-CAPS or all-lower one
      // so the sidebar shows "Zorg" rather than "ZORG" when both exist.
      if (!prev || (prev === prev.toUpperCase() && raw !== raw!.toUpperCase())) {
        seen.set(key, raw!);
      }
    }
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  }, [sessions]);
  // Additional names the user has created this session that aren't tagged yet
  const [pendingClients, setPendingClients] = useState<string[]>([]);
  // Clients that have been persisted via PUT /clients/config but don't
  // yet have any tagged sessions. Their display_name comes from the
  // backend; we dedupe against taggedClients case-insensitively so a
  // configured client that later gets a session doesn't show twice.
  const configuredClients = useMemo<string[]>(() => {
    const out: string[] = [];
    for (const cfg of Object.values(clientConfigs)) {
      const name = cfg.display_name || "";
      if (name) out.push(name);
    }
    return out;
  }, [clientConfigs]);
  const clients = useMemo(() => {
    const seen = new Map<string, string>();
    for (const name of [...taggedClients, ...configuredClients, ...pendingClients]) {
      const key = name.toLowerCase();
      if (!seen.has(key)) seen.set(key, name);
    }
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  }, [taggedClients, configuredClients, pendingClients]);
  const [selected, setSelected] = useState<string>("");
  const [showNewClient, setShowNewClient] = useState(false);
  const [newClientName, setNewClientName] = useState("");
  const [showTagMeetings, setShowTagMeetings] = useState(false);
  const [showAiSuggest, setShowAiSuggest] = useState(false);

  // Project sub-selection (null = show all meetings for this client)
  const [selectedProject, setSelectedProject] = useState<string | null>(null);
  // Which stat-card drill-down (if any) is open below the stat grid.
  const [drill, setDrill] = useState<"actions" | "decisions" | null>(null);
  // Extra projects the user has created for this client but hasn't tagged yet
  const [pendingProjectsByClient, setPendingProjectsByClient] = useState<Record<string, string[]>>({});
  const [showNewProject, setShowNewProject] = useState(false);
  const [newProjectName, setNewProjectName] = useState("");
  const [showTagProject, setShowTagProject] = useState(false);

  // Reset project sub-selection whenever we switch clients
  useEffect(() => {
    setSelectedProject(null);
  }, [selected]);

  // A drill-down open for one client/project's Open Actions or Decisions
  // stops meaning anything once the filter changes underneath it — close
  // it so the panel never shows stale rows for the newly-selected scope.
  useEffect(() => {
    setDrill(null);
  }, [selected, selectedProject]);

  useEffect(() => {
    if (!selected && clients.length > 0) setSelected(clients[0]);
  }, [clients, selected]);

  const handleCreate = async () => {
    const n = newClientName.trim();
    if (!n) return;
    // Persist immediately so the client survives a reload even if the
    // user closes the "Tag Meetings" dialog without tagging anything.
    // The empty export_folder is fine — it just means "no designated
    // export folder yet", same as any tagged client that hasn't had
    // one configured.
    try {
      await api.setClientConfig(n, { export_folder: "" });
    } catch (e) {
      toast.error(`Could not save client: ${e instanceof Error ? e.message : e}`);
      return;
    }
    // Optimistic local update so the new client shows up immediately
    // without waiting on the refetch round-trip.
    setPendingClients((prev) => Array.from(new Set([...prev, n])));
    setSelected(n);
    setShowNewClient(false);
    setNewClientName("");
    setShowTagMeetings(true);
    toast.success(`Client "${n}" created — tag meetings to it (or close to add later)`);
    // Refresh from backend so configuredClients picks up the new entry
    // and the optimistic pendingClients slot becomes redundant.
    refreshClientConfigs();
  };

  // A failed config load must NOT fall through to "No clients yet" —
  // that's the empty state for a genuinely new user, and rendering it
  // over a roster we simply couldn't read is what made created clients
  // look deleted.
  if (configsFailed && clients.length === 0) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="text-center max-w-md space-y-3 rounded-2xl border border-amber-500/25 bg-amber-500/10 p-6">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 px-3 py-1 text-xs font-medium text-amber-700 dark:text-amber-300">
            <AlertTriangle className="h-3.5 w-3.5" aria-hidden />
            Load problem
          </div>
          <h3 className="text-base font-semibold">Couldn&apos;t load your clients</h3>
          <p className="text-sm text-muted-foreground">
            Your saved clients couldn&apos;t be read just now — this is a
            load problem, not missing data. Nothing has been deleted.
            Retrying automatically…
          </p>
          <Button variant="outline" onClick={() => void refreshClientConfigs()}>
            Retry
          </Button>
        </div>
      </div>
    );
  }

  if (clients.length === 0 && !showNewClient) {
    return (
      <div className="flex h-full items-center justify-center">
        <div className="text-center max-w-sm space-y-4">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-muted text-2xl">
            🏢
          </div>
          <div>
            <h3 className="text-base font-semibold mb-1">No clients yet</h3>
            <p className="text-sm text-muted-foreground">
              Create a client to organize meetings by customer or account.
            </p>
          </div>
          <Button onClick={() => setShowNewClient(true)}>
            <Plus className="h-4 w-4 mr-2" />
            Create Your First Client
          </Button>
          <NewClientDialog
            open={showNewClient}
            onOpenChange={setShowNewClient}
            name={newClientName}
            setName={setNewClientName}
            onCreate={handleCreate}
          />
        </div>
      </div>
    );
  }

  const clientSessions = sessions.filter((s) => norm(s.client) === norm(selected));
  const totalSeconds = clientSessions.reduce((sum, s) => sum + s.duration_s, 0);

  // Projects that have been tagged on real meetings for this client …
  const taggedProjects = Array.from(
    new Set(clientSessions.map((s) => s.project).filter(Boolean))
  ).sort();
  // … plus any the user created but hasn't tagged yet (pending, per-client)
  const pendingForThisClient = pendingProjectsByClient[selected] || [];
  const projectsList = Array.from(new Set([...taggedProjects, ...pendingForThisClient])).sort();

  // Meetings to show in the table (filtered by project chip if one is active)
  const visibleSessions = selectedProject
    ? clientSessions.filter((s) => s.project === selectedProject)
    : clientSessions;
  const visibleSeconds = visibleSessions.reduce((sum, s) => sum + s.duration_s, 0);
  // Counts and the drill-down panel both read through parseOpenActions /
  // parseDecisions (defined near the other module-scope helpers below) so
  // the number on the stat card and the number of rows in the panel can
  // never disagree.
  const openActions = visibleSessions.reduce(
    (count, s) => count + parseOpenActions(s.action_items).length, 0
  );
  const decisions = visibleSessions.reduce(
    (count, s) => count + parseDecisions(s.decisions).length, 0
  );

  const handleCreateProject = () => {
    const n = newProjectName.trim();
    if (!n || !selected) return;
    setPendingProjectsByClient((prev) => {
      const existing = prev[selected] || [];
      return { ...prev, [selected]: Array.from(new Set([...existing, n])) };
    });
    setSelectedProject(n);
    setShowNewProject(false);
    setNewProjectName("");
    setShowTagProject(true);
    toast.success(`Project "${n}" ready under ${selected} — tag meetings to it`);
  };

  return (
    <div className="mx-auto max-w-6xl grid grid-cols-1 md:grid-cols-[240px_minmax(0,1fr)] gap-6">
      {/* Client list sidebar */}
      <div className="space-y-2 min-w-0">
        {/* Partial failure: tagged clients still render from `sessions`,
            but any client with no meetings lives only in the config we
            just failed to read. Say so rather than quietly showing a
            short list. */}
        {configsFailed && clients.length > 0 && (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/5 px-2.5 py-2 text-[11px] leading-snug">
            <span className="font-medium">Client list may be incomplete.</span>{" "}
            Clients with no meetings yet couldn&apos;t be loaded. Retrying…
          </div>
        )}
        <div className="flex items-center justify-between px-1">
          <Label className="text-[10px] uppercase tracking-wider text-muted-foreground">
            Clients ({clients.length})
          </Label>
          <Button
            size="sm" variant="ghost"
            className="h-6 w-6 p-0"
            onClick={() => setShowNewClient(true)}
          >
            <Plus className="h-3.5 w-3.5" />
          </Button>
        </div>
        <div className="space-y-0.5">
          {clients.map((c) => {
            const count = sessions.filter((s) => norm(s.client) === norm(c)).length;
            return (
              <button
                key={c}
                onClick={() => setSelected(c)}
                className={`w-full text-left flex items-center justify-between rounded-md px-2.5 py-2 text-sm transition-colors ${
                  selected === c
                    ? "bg-accent text-accent-foreground font-medium"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                }`}
              >
                <span className="truncate">{c}</span>
                <Badge variant="outline" className="text-[10px] shrink-0">{count}</Badge>
              </button>
            );
          })}
        </div>
      </div>

      {/* Selected client detail */}
      <div className="space-y-6 min-w-0">
        <div className="flex items-center justify-between gap-3 min-w-0">
          <div className="min-w-0">
            <h2 className="text-xl font-semibold truncate">{selected}</h2>
            <p className="text-xs text-muted-foreground">
              {clientSessions.length} meetings · {projectsList.length} projects · {formatDuration(totalSeconds)} total
            </p>
          </div>
          <div className="flex gap-2">
            {/* No "Rename" button here. There used to be one, opening a
                dialog that only bulk-retagged sessions — it left the
                client's CONFIG and its indexed documents behind under
                the old name, which is exactly the stranded state the
                merge feature was built to repair. Renaming now lives in
                ManageClientCard below, in one place, on the complete
                implementation. */}
            <Button variant="outline" size="sm" onClick={() => setShowAiSuggest(true)}>
              <Sparkles className="h-3.5 w-3.5 mr-2" />
              AI Suggest
            </Button>
            <Button size="sm" onClick={() => setShowTagMeetings(true)}>
              <Tag className="h-3.5 w-3.5 mr-2" />
              Tag Meetings
            </Button>
          </div>
        </div>

        <ManageClientCard
          client={selected}
          allClients={clients}
          onRenamed={(newName) => {
            setSelected(newName);
            void refreshClientConfigs();
          }}
          onDeleted={() => {
            setSelected("");
            void refreshClientConfigs();
          }}
        />

        <DesignatedFolderCard
          client={selected}
          folder={clientConfigs[selected.trim().toLowerCase()]?.export_folder || ""}
          onSaved={(folder) => {
            setClientConfigs((prev) => ({
              ...prev,
              [selected.trim().toLowerCase()]: {
                ...prev[selected.trim().toLowerCase()],
                export_folder: folder,
              },
            }));
          }}
        />

        <KnowledgeFolderCard
          client={selected}
          folder={clientConfigs[selected.trim().toLowerCase()]?.knowledge_folder || ""}
          exportFolder={clientConfigs[selected.trim().toLowerCase()]?.export_folder || ""}
          onSaved={(folder) => {
            setClientConfigs((prev) => ({
              ...prev,
              [selected.trim().toLowerCase()]: {
                ...prev[selected.trim().toLowerCase()],
                export_folder: prev[selected.trim().toLowerCase()]?.export_folder || "",
                knowledge_folder: folder,
              },
            }));
          }}
        />

        {/* Projects under this client — click a chip to filter below */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between py-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <FolderKanban className="h-4 w-4 text-primary" />
              Projects
            </CardTitle>
            <div className="flex gap-2">
              {/* Portal binding lives HERE, with the rest of the
                  per-client/per-project configuration — not in the
                  Engagements view, which is where the register is
                  read. Bindings are
                  strictly per-project, so the control appears only
                  when one is selected. */}
              {selected && selectedProject && (
                <PortalSyncControls
                  client={selected}
                  project={selectedProject}
                  mode="manage"
                />
              )}
              {/* Context Hub can take a whole client or one project, so
                  it shows as soon as a client is selected and follows the
                  project chip when one is picked. */}
              {selected && (
                <HubSyncControls client={selected} project={selectedProject || ""} />
              )}
              {/* Renaming a project moved out of a header dialog and
                  into ManageProjectCard below, so it sits next to the
                  delete it belongs with and reads the same as the
                  client card. A control that only appears once you have
                  already drilled into a project is one nobody finds. */}
              <Button size="sm" variant="outline" onClick={() => setShowNewProject(true)}>
                <Plus className="h-3.5 w-3.5 mr-2" />
                New Project
              </Button>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            {projectsList.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No projects yet. Create one to group meetings into workstreams.
              </p>
            ) : (
              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => setSelectedProject(null)}
                  className={`rounded-full border px-3 py-1 text-xs transition-colors ${
                    selectedProject === null
                      ? "bg-primary text-primary-foreground border-primary"
                      : "bg-background hover:bg-accent"
                  }`}
                >
                  All ({clientSessions.length})
                </button>
                {projectsList.map((p) => {
                  const count = clientSessions.filter((s) => s.project === p).length;
                  const active = selectedProject === p;
                  return (
                    <button
                      key={p}
                      onClick={() => setSelectedProject(active ? null : p)}
                      className={`group flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors ${
                        active
                          ? "bg-primary text-primary-foreground border-primary"
                          : "bg-background hover:bg-accent"
                      }`}
                    >
                      <span>{p}</span>
                      <Badge variant="outline" className={`text-[10px] ${active ? "border-primary-foreground/40 text-primary-foreground" : ""}`}>
                        {count}
                      </Badge>
                    </button>
                  );
                })}
                {selectedProject && (
                  <Button
                    size="sm"
                    onClick={() => setShowTagProject(true)}
                    className="h-7 text-xs ml-2"
                  >
                    <Tag className="h-3 w-3 mr-1.5" />
                    Tag to {selectedProject}
                  </Button>
                )}
              </div>
            )}
          </CardContent>
        </Card>

        {selectedProject && (
          <ManageProjectCard
            client={selected}
            project={selectedProject}
            allProjects={projectsList}
            meetingCount={
              clientSessions.filter((s) => s.project === selectedProject).length
            }
            onRenamed={(newName) => { setSelectedProject(newName); onReload(); }}
            onDeleted={() => { setSelectedProject(null); onReload(); }}
          />
        )}

        {/* Stat cards — reflect the current filter (all client meetings OR just the selected project).
            Open Actions and Decisions double as toggles for the drill-down panel below; a card
            with nothing behind it (value 0) stays non-interactive since there's nothing to open. */}
        <div className="grid grid-cols-4 gap-3">
          <StatCard label="Meetings" value={visibleSessions.length.toString()} />
          <StatCard label="Hours" value={(visibleSeconds / 3600).toFixed(1)} />
          <StatCard
            label="Open Actions"
            value={openActions.toString()}
            active={drill === "actions"}
            onClick={openActions > 0 ? () => setDrill((d) => (d === "actions" ? null : "actions")) : undefined}
          />
          <StatCard
            label="Decisions"
            value={decisions.toString()}
            active={drill === "decisions"}
            onClick={decisions > 0 ? () => setDrill((d) => (d === "decisions" ? null : "decisions")) : undefined}
          />
        </div>

        {drill && (
          <DrillDownCard
            kind={drill}
            sessions={visibleSessions}
            onClose={() => setDrill(null)}
            onOpenSession={onOpenSession}
          />
        )}

        {/* Meetings list */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">
              {selectedProject ? `Meetings in "${selectedProject}"` : "Meetings"}
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {visibleSessions.length === 0 ? (
              <p className="text-sm text-muted-foreground py-8 text-center">
                {selectedProject
                  ? `No meetings in "${selectedProject}" yet. Click "Tag to ${selectedProject}" above.`
                  : "No meetings tagged with this client yet. Click \"Tag Meetings\" above."}
              </p>
            ) : (
              visibleSessions.map((s) => (
                <button
                  key={s.session_id}
                  onClick={() => onOpenSession(s.session_id)}
                  className="w-full text-left flex items-center gap-3 border-b last:border-b-0 p-3 hover:bg-muted/40 transition-colors text-sm"
                >
                  <div className="flex-1 min-w-0">
                    <div className="truncate font-medium">{s.display_name}</div>
                    <div className="text-xs text-muted-foreground">
                      {s.started_at ? new Date(s.started_at).toLocaleDateString() : ""}
                      {s.project && <> · <span>{s.project}</span></>}
                      {" · "}{formatDuration(s.duration_s)}
                    </div>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    {s.has_summary && <Badge variant="outline" className="text-[10px]">✨</Badge>}
                    {s.has_action_items && <Badge variant="outline" className="text-[10px]">📋</Badge>}
                    {s.has_decisions && <Badge variant="outline" className="text-[10px]">🎯</Badge>}
                  </div>
                </button>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      {/* Dialogs */}
      <NewClientDialog
        open={showNewClient}
        onOpenChange={setShowNewClient}
        name={newClientName}
        setName={setNewClientName}
        onCreate={handleCreate}
      />

      <TagMeetingsDialog
        open={showTagMeetings}
        onOpenChange={setShowTagMeetings}
        client={selected}
        sessions={sessions}
        onDone={onReload}
      />

      <AiSuggestDialog
        open={showAiSuggest}
        onOpenChange={setShowAiSuggest}
        client={selected}
        onDone={onReload}
      />

      <NewProjectDialog
        open={showNewProject}
        onOpenChange={setShowNewProject}
        client={selected}
        name={newProjectName}
        setName={setNewProjectName}
        onCreate={handleCreateProject}
      />

      <TagProjectDialog
        open={showTagProject}
        onOpenChange={setShowTagProject}
        client={selected}
        project={selectedProject || ""}
        sessions={sessions}
        onDone={onReload}
      />
    </div>
  );
}

function NewProjectDialog({
  open, onOpenChange, client, name, setName, onCreate,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  client: string;
  name: string;
  setName: (s: string) => void;
  onCreate: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>New Project under {client}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 py-2">
          <div className="space-y-2">
            <Label>Project Name</Label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. AWS Connect PoC"
              autoFocus
              onKeyDown={(e) => e.key === "Enter" && onCreate()}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            After creating, you&apos;ll tag meetings under <strong>{client}</strong> to this project.
          </p>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={onCreate} disabled={!name.trim()}>Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function TagProjectDialog({
  open, onOpenChange, client, project, sessions, onDone,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  client: string;
  project: string;
  sessions: SessionSummary[];
  onDone: () => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    if (open) setSelected(new Set());
  }, [open, project]);

  // Scope: meetings under this client that aren't already in this project
  const available = sessions.filter((s) =>
    s.client === client &&
    s.project !== project &&
    (!filter || s.display_name.toLowerCase().includes(filter.toLowerCase()))
  );

  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id); else next.add(id);
    setSelected(next);
  };

  const apply = async () => {
    if (selected.size === 0 || !project) return;
    setApplying(true);
    try {
      // Set both client and project so untagged-client meetings get both at once
      const res = await api.bulkTag(Array.from(selected), client, project);
      toast.success(`Tagged ${res.updated} meetings to ${client} / ${project}`);
      onDone();
      onOpenChange(false);
    } catch (e) {
      toast.error(`Tag failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setApplying(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col p-0 gap-0">
        <DialogHeader className="px-6 py-4 border-b">
          <DialogTitle>
            Tag meetings to <span className="text-primary">{project}</span>
          </DialogTitle>
          <p className="text-xs text-muted-foreground mt-1">
            Only showing meetings under <strong>{client}</strong>. To add a meeting from a different
            client, re-tag its client first.
          </p>
        </DialogHeader>
        <div className="px-6 py-3 border-b">
          <Input
            placeholder="Filter meetings..."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            autoComplete="off"
          />
        </div>
        <div className="flex-1 overflow-y-auto">
          {available.length === 0 ? (
            <p className="text-sm text-muted-foreground p-8 text-center">
              No untagged meetings for {client}.
            </p>
          ) : (
            available.map((s) => (
              <label
                key={s.session_id}
                className="flex items-center gap-3 border-b last:border-b-0 p-3 hover:bg-muted/40 cursor-pointer text-sm"
              >
                <input
                  type="checkbox"
                  checked={selected.has(s.session_id)}
                  onChange={() => toggle(s.session_id)}
                  className="h-4 w-4"
                />
                <div className="flex-1 min-w-0">
                  <div className="truncate font-medium">{s.display_name}</div>
                  <div className="text-xs text-muted-foreground">
                    {s.started_at ? new Date(s.started_at).toLocaleDateString() : ""}
                    {s.project && <> · currently: <span className="text-amber-600">{s.project}</span></>}
                  </div>
                </div>
              </label>
            ))
          )}
        </div>
        <DialogFooter className="px-6 py-3 border-t">
          <p className="text-sm text-muted-foreground mr-auto">{selected.size} selected</p>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={apply} disabled={selected.size === 0 || applying}>
            {applying ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : null}
            Apply Tag
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function StatCard({
  label, value, onClick, active,
}: {
  label: string;
  value: string;
  onClick?: () => void;
  active?: boolean;
}) {
  // Cards with no onClick must stay exactly as they render today — non-
  // interactive, no hover, no button semantics — so this branches on
  // whether the caller passed one rather than always rendering a button.
  if (!onClick) {
    return (
      <Card>
        <CardContent className="p-4">
          <div className="text-2xl font-bold text-primary">{value}</div>
          <div className="text-xs text-muted-foreground mt-1">{label}</div>
        </CardContent>
      </Card>
    );
  }
  return (
    <Card className={`p-0 ${active ? "border-primary bg-accent" : ""}`}>
      <button
        type="button"
        onClick={onClick}
        className={`w-full text-left rounded-xl p-4 cursor-pointer transition-colors hover:bg-accent/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
          active ? "bg-accent" : ""
        }`}
      >
        <div className="text-2xl font-bold text-primary">{value}</div>
        <div className="text-xs text-muted-foreground mt-1">{label}</div>
      </button>
    </Card>
  );
}

// Inline drill-down for the Open Actions / Decisions stat cards. Rows come
// from parseOpenActions / parseDecisions (defined below) so the panel can
// never show a count that disagrees with the stat card above it.
function DrillDownCard({
  kind, sessions, onClose, onOpenSession,
}: {
  kind: "actions" | "decisions";
  sessions: SessionSummary[];
  onClose: () => void;
  onOpenSession: (id: string) => void;
}) {
  // Group by meeting, skipping any meeting that contributes zero items —
  // scoped to the sessions already filtered by the active project chip.
  const groups = sessions
    .map((s) => ({
      session: s,
      items: kind === "actions" ? parseOpenActions(s.action_items) : parseDecisions(s.decisions),
    }))
    .filter((g) => g.items.length > 0);
  const total = groups.reduce((sum, g) => sum + g.items.length, 0);
  const title = kind === "actions" ? "Open Actions" : "Decisions";

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between py-3">
        <CardTitle className="text-sm">
          {title} ({total})
        </CardTitle>
        <Button size="sm" variant="ghost" className="h-6 w-6 p-0" onClick={onClose}>
          <X className="h-3.5 w-3.5" />
        </Button>
      </CardHeader>
      <CardContent className="pt-0 max-h-[420px] overflow-y-auto space-y-4">
        {/* Can't actually render empty — 0 isn't clickable — but a filter
            change could still land here between renders, so say so rather
            than showing a blank box. */}
        {groups.length === 0 ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            Nothing to show for the current filter.
          </p>
        ) : (
          groups.map(({ session: s, items }) => (
            <div key={s.session_id}>
              <button
                onClick={() => onOpenSession(s.session_id)}
                className="w-full text-left flex items-center justify-between gap-2 group"
                title="Open this meeting"
              >
                <span className="text-xs font-medium truncate group-hover:underline">
                  {s.display_name}
                  <span className="text-muted-foreground font-normal">
                    {" · "}{s.started_at ? new Date(s.started_at).toLocaleDateString() : ""}
                  </span>
                </span>
                <span className="text-[10px] text-muted-foreground shrink-0">Open</span>
              </button>
              <ul className="mt-1.5 space-y-1">
                {items.map((item, i) => (
                  <li key={i} className="text-xs text-muted-foreground pl-3 border-l-2 border-border">
                    {item}
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}
      </CardContent>
    </Card>
  );
}

function NewClientDialog({
  open, onOpenChange, name, setName, onCreate,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  name: string;
  setName: (s: string) => void;
  onCreate: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Create Client</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 py-2">
          <div className="space-y-2">
            <Label>Client Name</Label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Initech"
              autoFocus
              onKeyDown={(e) => e.key === "Enter" && onCreate()}
            />
          </div>
          <p className="text-xs text-muted-foreground">
            After creating, you&apos;ll be prompted to tag meetings to this client.
          </p>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={onCreate} disabled={!name.trim()}>Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function TagMeetingsDialog({
  open, onOpenChange, client, sessions, onDone,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  client: string;
  sessions: SessionSummary[];
  onDone: () => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    if (open) setSelected(new Set());
  }, [open]);

  const available = sessions.filter((s) =>
    s.client !== client &&
    (!filter || s.display_name.toLowerCase().includes(filter.toLowerCase()))
  );

  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id); else next.add(id);
    setSelected(next);
  };

  const apply = async () => {
    if (selected.size === 0) return;
    setApplying(true);
    try {
      const res = await api.bulkTag(Array.from(selected), client);
      toast.success(`Tagged ${res.updated} meetings to ${client}`);
      onDone();
      onOpenChange(false);
    } catch (e) {
      toast.error(`Tag failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setApplying(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col p-0 gap-0">
        <DialogHeader className="px-6 py-4 border-b">
          <DialogTitle>Tag Meetings to &quot;{client}&quot;</DialogTitle>
        </DialogHeader>
        <div className="px-6 py-3 border-b">
          <Input
            placeholder="Filter meetings..."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            autoComplete="off"
          />
        </div>
        <div className="flex-1 overflow-y-auto">
          {available.length === 0 ? (
            <p className="text-sm text-muted-foreground p-8 text-center">
              No untagged meetings match.
            </p>
          ) : (
            available.map((s) => (
              <label
                key={s.session_id}
                className="flex items-center gap-3 border-b last:border-b-0 p-3 hover:bg-muted/40 cursor-pointer text-sm"
              >
                <input
                  type="checkbox"
                  checked={selected.has(s.session_id)}
                  onChange={() => toggle(s.session_id)}
                  className="h-4 w-4"
                />
                <div className="flex-1 min-w-0">
                  <div className="truncate font-medium">{s.display_name}</div>
                  <div className="text-xs text-muted-foreground">
                    {s.started_at ? new Date(s.started_at).toLocaleDateString() : ""}
                    {s.client && <> · currently: <span className="text-amber-600">{s.client}</span></>}
                  </div>
                </div>
              </label>
            ))
          )}
        </div>
        <DialogFooter className="px-6 py-3 border-t">
          <p className="text-sm text-muted-foreground mr-auto">{selected.size} selected</p>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={apply} disabled={selected.size === 0 || applying}>
            {applying ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : null}
            Apply Tag
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AiSuggestDialog({
  open, onOpenChange, client, onDone,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  client: string;
  onDone: () => void;
}) {
  const [loading, setLoading] = useState(false);
  const [suggestions, setSuggestions] = useState<Array<{
    session_id: string;
    display_name: string;
    started_at: string;
    confidence: number;
    reason: string;
  }>>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    if (open && client) {
      setSuggestions([]);
      setSelected(new Set());
      setLoading(true);
      api.suggestTagging(client)
        .then((res) => {
          setSuggestions(res.suggestions);
          // Auto-select high-confidence ones
          const auto = new Set(
            res.suggestions
              .filter((s) => s.confidence >= 0.75)
              .map((s) => s.session_id)
          );
          setSelected(auto);
        })
        .catch((e) => toast.error(`AI suggest failed: ${e instanceof Error ? e.message : e}`))
        .finally(() => setLoading(false));
    }
  }, [open, client]);

  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id); else next.add(id);
    setSelected(next);
  };

  const apply = async () => {
    if (selected.size === 0) return;
    setApplying(true);
    try {
      await api.bulkTag(Array.from(selected), client);
      toast.success(`Tagged ${selected.size} meetings to ${client}`);
      onDone();
      onOpenChange(false);
    } catch (e) {
      toast.error(`Tag failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setApplying(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col p-0 gap-0">
        <DialogHeader className="px-6 py-4 border-b">
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            AI-Suggested Meetings for &quot;{client}&quot;
          </DialogTitle>
          <p className="text-xs text-muted-foreground mt-1">
            Claude reviews your past meetings and suggests which belong to this client.
          </p>
        </DialogHeader>
        <div className="flex-1 overflow-y-auto">
          {loading ? (
            <div className="flex items-center justify-center py-12 text-muted-foreground">
              <Loader2 className="h-6 w-6 animate-spin mr-2" />
              Analyzing meetings…
            </div>
          ) : suggestions.length === 0 ? (
            <p className="text-sm text-muted-foreground p-8 text-center">
              No matching meetings found.
            </p>
          ) : (
            suggestions.map((s) => (
              <label
                key={s.session_id}
                className="flex items-start gap-3 border-b last:border-b-0 p-3 hover:bg-muted/40 cursor-pointer text-sm"
              >
                <input
                  type="checkbox"
                  checked={selected.has(s.session_id)}
                  onChange={() => toggle(s.session_id)}
                  className="h-4 w-4 mt-0.5"
                />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium truncate">{s.display_name}</span>
                    <Badge
                      variant="outline"
                      className={`text-[10px] ${
                        s.confidence >= 0.8 ? "border-green-500 text-green-700" :
                        s.confidence >= 0.6 ? "border-blue-500 text-blue-700" :
                        "border-muted-foreground"
                      }`}
                    >
                      {Math.round(s.confidence * 100)}%
                    </Badge>
                  </div>
                  <div className="text-xs text-muted-foreground mt-0.5">
                    {s.started_at ? new Date(s.started_at).toLocaleDateString() : ""}
                  </div>
                  <div className="text-xs mt-1 text-muted-foreground italic">{s.reason}</div>
                </div>
              </label>
            ))
          )}
        </div>
        <DialogFooter className="px-6 py-3 border-t">
          <p className="text-sm text-muted-foreground mr-auto">{selected.size} of {suggestions.length} selected</p>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Close</Button>
          <Button onClick={apply} disabled={selected.size === 0 || applying}>
            {applying ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : null}
            Apply to {selected.size}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Renaming, merging and deleting a client.
 *
 * Built because there was no way to remove or correct one, and a real
 * install ended up with both "Northwind" and "Nortwind" configured —
 * the misspelling holding no folders, and every meeting tagged to it
 * orphaned from the real account's data.
 *
 * Deleting the typo would not have repaired that: the meetings would
 * still carry the wrong tag. The operation that repairs it is a MERGE,
 * so renaming onto an existing client is a first-class path here and
 * the word "merge" appears on the button when that is what will happen.
 *
 * Nothing in this card can delete a recording, in any mode.
 */
function ManageClientCard({
  client,
  allClients,
  onRenamed,
  onDeleted,
}: {
  client: string;
  allClients: string[];
  onRenamed: (newName: string) => void;
  onDeleted: () => void;
}) {
  const [newName, setNewName] = useState(client);
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [untagOnDelete, setUntagOnDelete] = useState(false);

  useEffect(() => {
    setNewName(client);
    setConfirmingDelete(false);
    setUntagOnDelete(false);
  }, [client]);

  const trimmed = newName.trim();
  const unchanged = trimmed === client;
  // Rename-vs-merge is decided in lib/client-admin, which mirrors the
  // backend's plan_rename and is tested against the same cases. The
  // button's label has to match what the server will actually do.
  const willMerge = isMerge(client, trimmed, allClients);

  const doRename = async () => {
    setBusy(true);
    try {
      const res = await api.renameClient(client, trimmed);
      if (res.noop) return;
      toast.success(
        `${res.merged ? "Merged" : "Renamed"} to ${trimmed} — `
        + `${res.sessions_retagged} meeting${res.sessions_retagged === 1 ? "" : "s"}`
        + `${res.documents_rekeyed ? `, ${res.documents_rekeyed} document${res.documents_rekeyed === 1 ? "" : "s"}` : ""}`
        + " moved."
      );
      onRenamed(trimmed);
    } catch (e) {
      toast.error(`Rename failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };

  const doDelete = async () => {
    setBusy(true);
    try {
      const res = await api.deleteClient(client, untagOnDelete);
      toast.success(
        untagOnDelete
          ? `Deleted ${client}. ${res.sessions_untagged} meeting${res.sessions_untagged === 1 ? "" : "s"} kept, now untagged.`
          : `Deleted ${client}'s settings. Its meetings keep their tag.`
      );
      onDeleted();
    } catch (e) {
      toast.error(`Delete failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
      setConfirmingDelete(false);
    }
  };

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm flex items-center gap-2">
          <Pencil className="h-4 w-4 text-primary" />
          Rename or remove this client
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          <Label>Client name</Label>
          <div className="flex gap-2">
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={client}
            />
            <Button
              size="sm"
              onClick={doRename}
              disabled={busy || unchanged || !trimmed}
              variant={willMerge ? "default" : "outline"}
            >
              {busy ? <Loader2 className="h-3 w-3 animate-spin" />
                    : willMerge ? "Merge" : "Rename"}
            </Button>
          </div>
          {willMerge ? (
            // Say "merge" plainly. Users accept a rename readily and
            // should think harder about folding two clients together.
            <p className="text-xs text-amber-600 dark:text-amber-500">
              <AlertTriangle className="mr-1 inline h-3 w-3" />
              <strong>{trimmed}</strong> already exists — this merges the
              two. Every meeting and document under {client} moves across,
              and {trimmed} keeps its own folders. This can&apos;t be
              undone with a button, but nothing is deleted.
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">
              Moves this client&apos;s meetings and indexed documents to the
              new name. Use this to fix a misspelling — renaming to a name
              that already exists merges the two.
            </p>
          )}
        </div>

        <div className="space-y-2 border-t pt-4">
          {!confirmingDelete ? (
            <Button size="sm" variant="outline" disabled={busy}
                    onClick={() => setConfirmingDelete(true)}>
              <Trash2 className="mr-1 h-3 w-3" /> Delete client
            </Button>
          ) : (
            <div className="space-y-3 rounded-md border border-destructive/40 p-3">
              <p className="text-sm font-medium">Delete {client}?</p>
              {/* The reassurance that matters most, stated first. */}
              <p className="text-xs text-muted-foreground">
                <strong>Your recordings are never deleted.</strong> A client
                is a name and its folder settings; the meetings stay in
                your archive either way.
              </p>
              <label className="flex items-start gap-2 text-xs">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={untagOnDelete}
                  onChange={(e) => setUntagOnDelete(e.target.checked)}
                />
                <span>
                  Also remove this client&apos;s name from its meetings.
                  Leave unticked to keep the tag, so re-creating the client
                  later brings its history back.
                </span>
              </label>
              <div className="flex gap-2">
                <Button size="sm" variant="destructive" disabled={busy}
                        onClick={doDelete}>
                  {busy ? <Loader2 className="h-3 w-3 animate-spin" />
                        : "Delete"}
                </Button>
                <Button size="sm" variant="outline" disabled={busy}
                        onClick={() => setConfirmingDelete(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * Renaming, merging and deleting a PROJECT.
 *
 * Deliberately the same shape as ManageClientCard above, because to a
 * user these are the same operation at two levels and any difference
 * between them reads as a difference in what will happen.
 *
 * Projects are simpler than clients in one way that the copy should
 * say out loud: a project has no configuration of its own. It exists
 * only as a label on meetings, scoped to one client — "Phase 1" under
 * Acme and "Phase 1" under Globex are different projects that happen to
 * share a name. So deleting one clears the label and does nothing else,
 * and there is no folder or portal binding to lose.
 *
 * Like the client card, nothing here can delete a recording.
 */
function ManageProjectCard({
  client,
  project,
  allProjects,
  meetingCount,
  onRenamed,
  onDeleted,
}: {
  client: string;
  project: string;
  allProjects: string[];
  meetingCount: number;
  onRenamed: (newName: string) => void;
  onDeleted: () => void;
}) {
  const [newName, setNewName] = useState(project);
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  useEffect(() => {
    setNewName(project);
    setConfirmingDelete(false);
  }, [project, client]);

  const trimmed = newName.trim();
  const unchanged = trimmed === project;
  const willMerge = isMerge(project, trimmed, allProjects);

  const doRename = async () => {
    setBusy(true);
    try {
      const res = await api.renameProject(client, project, trimmed);
      toast.success(
        `${willMerge ? "Merged into" : "Renamed to"} ${trimmed} — `
        + `${pluralMeetings(res.sessions_retagged)} updated.`
      );
      onRenamed(trimmed);
    } catch (e) {
      toast.error(`Rename failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };

  const doDelete = async () => {
    setBusy(true);
    try {
      const res = await api.deleteProject(client, project);
      toast.success(
        `Deleted project ${project}. `
        + `${pluralMeetings(res.sessions_retagged)} kept, now unassigned.`
      );
      onDeleted();
    } catch (e) {
      toast.error(`Delete failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
      setConfirmingDelete(false);
    }
  };

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm flex items-center gap-2">
          <Pencil className="h-4 w-4 text-primary" />
          Rename or remove this project
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-2">
          <Label>Project name</Label>
          <div className="flex gap-2">
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={project}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !busy && !unchanged && trimmed) {
                  void doRename();
                }
              }}
            />
            <Button
              size="sm"
              onClick={doRename}
              disabled={busy || unchanged || !trimmed}
              variant={willMerge ? "default" : "outline"}
            >
              {busy ? <Loader2 className="h-3 w-3 animate-spin" />
                    : willMerge ? "Merge" : "Rename"}
            </Button>
          </div>
          {willMerge ? (
            <p className="text-xs text-amber-600 dark:text-amber-500">
              <AlertTriangle className="mr-1 inline h-3 w-3" />
              <strong>{trimmed}</strong> already exists under {client} —
              this folds the two together. All {pluralMeetings(meetingCount)}{" "}
              under {project} move across. Nothing is deleted.
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">
              Retags this project&apos;s {pluralMeetings(meetingCount)} under{" "}
              {client}. Renaming to a project that already exists merges
              the two.
            </p>
          )}
        </div>

        <div className="space-y-2 border-t pt-4">
          {!confirmingDelete ? (
            <Button size="sm" variant="outline" disabled={busy}
                    onClick={() => setConfirmingDelete(true)}>
              <Trash2 className="mr-1 h-3 w-3" /> Delete project
            </Button>
          ) : (
            <div className="space-y-3 rounded-md border border-destructive/40 p-3">
              <p className="text-sm font-medium">Delete {project}?</p>
              <p className="text-xs text-muted-foreground">
                <strong>Your recordings are never deleted.</strong> A
                project is only a label, so this clears it from{" "}
                {pluralMeetings(meetingCount)}. They stay under {client}
                {" "}with no project assigned, and you can retag them at
                any time.
              </p>
              <div className="flex gap-2">
                <Button size="sm" variant="destructive" disabled={busy}
                        onClick={doDelete}>
                  {busy ? <Loader2 className="h-3 w-3 animate-spin" />
                        : "Delete"}
                </Button>
                <Button size="sm" variant="outline" disabled={busy}
                        onClick={() => setConfirmingDelete(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}




function DesignatedFolderCard({
  client, folder, onSaved,
}: {
  client: string;
  folder: string;
  onSaved: (folder: string) => void;
}) {
  // Keep a local copy so typing doesn't have to round-trip through the
  // parent on every keystroke. Reset when the selected client changes
  // or the server-side folder value shifts (after a save).
  const [value, setValue] = useState(folder);
  const [saving, setSaving] = useState(false);
  useEffect(() => { setValue(folder); }, [client, folder]);

  // Mirror status. Before 2026-08-07 a session that never reached the
  // Designated Folder was completely invisible — the export worker
  // logged "giving up" after its retries and nothing surfaced. This
  // readout is what makes a gap noticeable instead of discovered months
  // later by opening the folder in Explorer.
  const [status, setStatus] = useState<ClientExportStatus | null>(null);
  const [syncing, setSyncing] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.getClientExportStatus(client));
    } catch {
      setStatus(null);
    }
  }, [client]);

  useEffect(() => { void loadStatus(); }, [loadStatus, folder]);

  const syncNow = async () => {
    setSyncing(true);
    try {
      const res = await api.reconcileClientExports(client);
      toast.success(
        res.queued
          ? `Queued ${res.queued} meeting${res.queued === 1 ? "" : "s"} to copy into the folder`
          : "Everything is already in the folder"
      );
      // Copies run on the background worker; re-check shortly after.
      setTimeout(() => { void loadStatus(); }, 4000);
    } catch (e) {
      toast.error(`Sync failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSyncing(false);
    }
  };

  const dirty = value.trim() !== (folder || "").trim();

  const save = async () => {
    setSaving(true);
    try {
      const res = await api.setClientConfig(client, { export_folder: value.trim() });
      onSaved(res.export_folder);
      toast.success(
        res.export_folder
          ? `Designated folder set for ${client}`
          : `Cleared designated folder for ${client}`
      );
    } catch (e) {
      toast.error(`Save failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  const openFolder = async () => {
    try {
      await api.openFolder({ kind: "client", client });
    } catch (e) {
      toast.error(`Could not open folder: ${e instanceof Error ? e.message : e}`);
    }
  };

  // Native folder picker (Tauri dialog plugin). Falls back silently if
  // the plugin isn't available — in dev-browser or if someone removes
  // the plugin — so the text field still works as a manual fallback.
  const pickFolder = async () => {
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const picked = await open({
        directory: true,
        multiple: false,
        title: `Pick designated folder for ${client}`,
        defaultPath: value || undefined,
      });
      if (typeof picked === "string") {
        setValue(picked);
      }
    } catch (e) {
      console.warn("Folder picker unavailable:", e);
      toast.error("Folder picker unavailable — paste the path manually");
    }
  };

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm flex items-center gap-2">
          <FolderOpen className="h-4 w-4 text-primary" />
          Designated Folder
        </CardTitle>
      </CardHeader>
      <CardContent className="pt-0 space-y-2">
        <p className="text-xs text-muted-foreground">
          New recordings, transcripts, summaries, and action items for{" "}
          <strong>{client}</strong> get copied here automatically after processing.
          Leave blank to skip auto-routing.
        </p>
        <div className="flex gap-2">
          <Input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Click Browse to pick a folder, or paste a path"
            autoComplete="off"
          />
          <Button variant="outline" onClick={pickFolder} title="Browse for folder">
            Browse…
          </Button>
          {folder && (
            <Button variant="outline" onClick={openFolder} title="Open folder in Explorer">
              <FolderOpen className="h-4 w-4" />
            </Button>
          )}
          <Button onClick={save} disabled={!dirty || saving}>
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Check className="h-3.5 w-3.5" />
            )}
          </Button>
        </div>
        {folder && status && (
          <div className="flex items-center justify-between gap-2 rounded-md border px-2.5 py-2">
            <div className="text-xs min-w-0">
              {!status.folder_present ? (
                <span className="text-amber-600 dark:text-amber-500">
                  Folder not reachable right now — nothing can be copied
                  until it&apos;s back.
                </span>
              ) : status.exportable === 0 ? (
                <span className="text-muted-foreground">
                  No processed meetings to copy yet.
                </span>
              ) : status.mirrored === status.exportable ? (
                <span className="text-muted-foreground">
                  All {status.exportable} meeting
                  {status.exportable === 1 ? "" : "s"} copied to this folder.
                </span>
              ) : (
                <span className="text-amber-600 dark:text-amber-500">
                  {status.mirrored} of {status.exportable} meetings copied —{" "}
                  {status.exportable - status.mirrored} still missing.
                </span>
              )}
            </div>
            <Button
              size="sm" variant="outline" onClick={syncNow}
              disabled={syncing || !status.folder_present}
              title="Copy any missing transcripts/summaries into this folder"
            >
              {syncing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Sync now"}
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// Single source of truth for "how many open actions / decisions does this
// meeting have" — the Open Actions / Decisions stat cards and the
// drill-down panel both call these, so the count on the card and the
// number of rows in the panel can never drift apart the way two separate
// regex passes eventually would.
function parseOpenActions(markdown: string): string[] {
  return (markdown.match(/^\s*-\s*\[\s\].*$/gm) || [])
    .map((line) => line.replace(/^\s*-\s*\[\s\]/, "").trim())
    .filter(Boolean);
}

function parseDecisions(markdown: string): string[] {
  return (markdown.match(/^##.*$/gm) || [])
    .map((line) => line.replace(/^#+\s*/, "").trim())
    .filter(Boolean);
}

interface DocumentSkipGroup {
  reason: string;
  expected: boolean;
  count: number;
  files: string[];
}

// A real Knowledge Folder can produce dozens of skips of the same
// shape (e.g. 40 .docx files all hitting the same missing-library
// reason) — dumping all of them as a flat list reads as a wall of
// text and buries the handful that actually differ. Grouping by the
// exact reason string collapses those identical-cause runs to one
// line with a count; the full per-file list stays available behind
// the disclosure below for anyone who needs to check a specific file.
function groupDocumentSkips(skipped: DocumentSkip[]): DocumentSkipGroup[] {
  const byReason = new Map<string, DocumentSkipGroup>();
  for (const s of skipped) {
    const existing = byReason.get(s.reason);
    if (existing) {
      existing.count += 1;
      existing.files.push(s.file);
    } else {
      byReason.set(s.reason, {
        reason: s.reason, expected: s.expected, count: 1, files: [s.file],
      });
    }
  }
  // Largest groups first — the count a user most needs to see (e.g.
  // "40 files — <reason>") shouldn't be buried below one-off skips.
  return Array.from(byReason.values()).sort((a, b) => b.count - a.count);
}

function KnowledgeFolderCard({
  client, folder, exportFolder, onSaved,
}: {
  client: string;
  folder: string;
  exportFolder: string;
  onSaved: (folder: string) => void;
}) {
  // Same local-copy-plus-reset pattern as DesignatedFolderCard — typing
  // shouldn't round-trip through the parent on every keystroke.
  const [value, setValue] = useState(folder);
  const [saving, setSaving] = useState(false);
  useEffect(() => { setValue(folder); }, [client, folder]);

  const [status, setStatus] = useState<ClientKnowledgeStatus | null>(null);
  const [reindexing, setReindexing] = useState(false);
  const [lastReport, setLastReport] = useState<{
    indexed: number; unchanged: number; total_chunks: number;
    skipped: DocumentSkip[];
  } | null>(null);
  // Full per-file skip list is collapsed by default (see
  // groupDocumentSkips) — reset the disclosure on every fresh reindex
  // so a newly-shortened or newly-lengthened list doesn't stay
  // expanded/collapsed from a previous run's state.
  const [showAllSkipped, setShowAllSkipped] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await api.getClientKnowledge(client));
    } catch {
      setStatus(null);
    }
  }, [client]);

  useEffect(() => { void loadStatus(); }, [loadStatus, folder]);

  const dirty = value.trim() !== (folder || "").trim();

  const reindex = useCallback(async () => {
    setReindexing(true);
    try {
      const report = await api.reindexClientKnowledge(client);
      setLastReport(report);
      setShowAllSkipped(false);
      const skippedCount = report.skipped.length;
      toast.success(
        `Indexed ${report.indexed} document${report.indexed === 1 ? "" : "s"}`
        + (report.unchanged ? ` · ${report.unchanged} unchanged` : "")
        + (skippedCount ? ` · ${skippedCount} skipped` : "")
      );
      void loadStatus();
    } catch (e) {
      toast.error(`Reindex failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setReindexing(false);
    }
  }, [client, loadStatus]);

  const save = async () => {
    setSaving(true);
    try {
      const res = await api.setClientConfig(client, { knowledge_folder: value.trim() });
      onSaved(res.knowledge_folder);
      toast.success(
        res.knowledge_folder
          ? `Knowledge folder set for ${client}`
          : `Cleared knowledge folder for ${client}`
      );
      // Setting a non-empty folder for the first time (or pointing it
      // somewhere new) has nothing searchable yet until it's indexed —
      // auto-trigger a reindex instead of leaving the user to notice
      // and click the button themselves.
      if (res.knowledge_folder) {
        void reindex();
      }
    } catch (e) {
      toast.error(`Save failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  // Native folder picker (Tauri dialog plugin), same fallback pattern as
  // DesignatedFolderCard: silently unavailable outside the packaged app,
  // the text field still works as a manual fallback.
  const pickFolder = async () => {
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const picked = await open({
        directory: true,
        multiple: false,
        title: `Pick knowledge folder for ${client}`,
        defaultPath: value || undefined,
      });
      if (typeof picked === "string") {
        setValue(picked);
      }
    } catch (e) {
      console.warn("Folder picker unavailable:", e);
      toast.error("Folder picker unavailable — paste the path manually");
    }
  };

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-primary" />
          Knowledge Folder
        </CardTitle>
      </CardHeader>
      <CardContent className="pt-0 space-y-2">
        <p className="text-xs text-muted-foreground">
          Point this at a folder of SOWs, notes, or requirements docs —
          they become searchable and feed Q&amp;A answers for{" "}
          <strong>{client}</strong>.
        </p>
        <div className="flex gap-2">
          <Input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Click Browse to pick a folder, or paste a path"
            autoComplete="off"
          />
          <Button variant="outline" onClick={pickFolder} title="Browse for folder">
            Browse…
          </Button>
          <Button onClick={save} disabled={!dirty || saving}>
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Check className="h-3.5 w-3.5" />
            )}
          </Button>
        </div>
        {/* Only worth offering when there's a Designated Folder to mirror.
            Checked state is derived from the input value rather than
            stored separately, so it can't drift out of sync with what's
            actually staged in the field. Toggling only stages the value
            (like typing does) — it deliberately does NOT save, so there's
            still exactly one save path and one reindex trigger below. */}
        {exportFolder && (
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={value.trim() === exportFolder.trim()}
              onChange={(e) => setValue(e.target.checked ? exportFolder : "")}
              className="accent-primary h-4 w-4 rounded border-border"
            />
            <span className="text-xs text-muted-foreground">
              Same as Designated Folder{" "}
              <span className="font-mono break-all">({exportFolder})</span>
            </span>
          </label>
        )}
        {folder && (
          <div className="flex items-center justify-between gap-2 rounded-md border px-2.5 py-2">
            <div className="text-xs min-w-0">
              {status === null ? (
                <span className="text-muted-foreground">Loading index status…</span>
              ) : !status.folder_present ? (
                <span className="text-amber-600 dark:text-amber-500">
                  Folder not reachable right now — nothing can be indexed
                  until it&apos;s back.
                </span>
              ) : status.indexed_documents === 0 &&
                   (status.files_indexable ?? 0) > 0 ? (
                // The state that hid for months: the folder is full and
                // the index is empty. Saying "not indexed yet" without
                // the count reads as "there is nothing here".
                <span className="text-amber-600 dark:text-amber-500">
                  {status.files_indexable} document
                  {status.files_indexable === 1 ? "" : "s"} in this folder,
                  none indexed — they are invisible to search and to your
                  AI assistant until you click Reindex.
                </span>
              ) : status.indexed_documents === 0 ? (
                <span className="text-muted-foreground">
                  Nothing to index — no readable documents found in this
                  folder
                  {(status.files_unsupported ?? 0) > 0
                    ? ` (${status.files_unsupported} file${
                        status.files_unsupported === 1 ? "" : "s"
                      } of unsupported types were skipped)`
                    : ""}
                  .
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {status.indexed_documents} document
                  {status.indexed_documents === 1 ? "" : "s"} indexed ·{" "}
                  {status.total_chunks} chunk
                  {status.total_chunks === 1 ? "" : "s"}
                  {(status.unindexed_documents ?? 0) > 0 && (
                    <>
                      {" · "}
                      <span className="text-amber-600 dark:text-amber-500">
                        {status.unindexed_documents} newer document
                        {status.unindexed_documents === 1 ? "" : "s"} not
                        indexed yet
                      </span>
                    </>
                  )}
                </span>
              )}
            </div>
            <Button
              size="sm" variant="outline" onClick={reindex}
              disabled={reindexing || (status ? !status.folder_present : false)}
              title="Re-scan the folder and (re)index changed documents"
            >
              {reindexing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <>
                  <RefreshCw className="h-3.5 w-3.5 mr-1.5" />
                  Reindex
                </>
              )}
            </Button>
          </div>
        )}
        {lastReport && lastReport.skipped.length > 0 && (() => {
          const groups = groupDocumentSkips(lastReport.skipped);
          // Files that were never going to be text (images, diagrams,
          // media, archives) aren't a problem — only give this the
          // amber "something needs attention" treatment when at least
          // one skip is a genuine gap (missing library, corrupt file,
          // truly unsupported extension).
          const hasRealSkip = lastReport.skipped.some((s) => !s.expected);
          return (
            <div
              className={
                hasRealSkip
                  ? "rounded-md border border-amber-500/40 bg-amber-500/5 px-2.5 py-2 space-y-1.5"
                  : "rounded-md border px-2.5 py-2 space-y-1.5"
              }
            >
              <div
                className={
                  hasRealSkip
                    ? "flex items-center gap-1.5 text-xs font-medium text-amber-600 dark:text-amber-500"
                    : "flex items-center gap-1.5 text-xs font-medium text-muted-foreground"
                }
              >
                {hasRealSkip && <AlertTriangle className="h-3.5 w-3.5 shrink-0" />}
                {lastReport.skipped.length} file
                {lastReport.skipped.length === 1 ? "" : "s"} skipped
              </div>
              <ul className="space-y-1">
                {groups.map((g) => (
                  <li key={g.reason} className="text-[11px] leading-snug text-muted-foreground">
                    <span className="font-medium text-foreground/80">{g.count}</span>{" "}
                    {g.count === 1 ? "file" : "files"} — {g.reason}
                  </li>
                ))}
              </ul>
              <button
                type="button"
                onClick={() => setShowAllSkipped((v) => !v)}
                className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
              >
                {showAllSkipped
                  ? <ChevronDown className="h-3 w-3 shrink-0" />
                  : <ChevronRight className="h-3 w-3 shrink-0" />}
                {showAllSkipped ? "Hide" : "Show"} all {lastReport.skipped.length}{" "}
                file{lastReport.skipped.length === 1 ? "" : "s"}
              </button>
              {showAllSkipped && (
                <ul className="space-y-1 border-t pt-1.5">
                  {lastReport.skipped.map((s, i) => (
                    <li key={i} className="text-[11px] leading-snug text-muted-foreground">
                      <span className="font-mono break-all">{s.file}</span>
                      {" — "}{s.reason}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })()}
      </CardContent>
    </Card>
  );
}
