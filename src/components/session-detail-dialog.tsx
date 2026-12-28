"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  api, openExternal, type ComposeLink, type SessionFull, type Speaker,
  formatDuration,
} from "@/lib/api";
import type { CoPilotBoardItem } from "@/lib/api";
import { followUps, openAsText } from "@/lib/copilot-followups";
import { countPeople, isUnattributed } from "@/lib/speakers";
import { countUnnamed } from "@/lib/hub-meetings";
import { callClock } from "@/lib/recap";
import { useRecordingStatus } from "@/lib/recording-status";
import { RecapBody } from "./live-recap";
import { toast } from "@/lib/notify";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  Tabs, TabsList, TabsTrigger, TabsContent,
} from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Loader2, Cog, Sparkles, ClipboardList, FileText, Target,
  Users, Save, X, Pencil, Check, StickyNote, Mail, Image as ImageIcon,
  Copy,
} from "lucide-react";

interface Props {
  sessionId: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChanged?: () => void;
  initialTab?: string;
  existingClients?: string[];
  // Map of normalized-client-name → list of projects tagged under that
  // client. When the user changes the Client field in the dialog, the
  // Project dropdown narrows to projects under THAT client rather than
  // listing projects from every customer.
  projectsByClient?: Record<string, string[]>;
}

// Fallback list used only when the backend is unreachable (dialog opens
// during a backend restart, etc.). Normally the real list comes from
// /templates and includes any custom templates the user has added.
const FALLBACK_TEMPLATES = [
  "General",
  "Requirements Gathering",
  "Design Review",
  "Sprint Planning",
  "Stakeholder Update",
];

// Titles for the "zero drafts" outcomes of Draft follow-up emails, keyed
// by the backend's `state` (services/follow_up_owners.py).
//
// Field repro 2026-08-19: a 43-minute meeting that plainly assigned work
// to several named people produced "Claude didn't attribute any items to
// a specific person". It had attributed them fine — the drafter's regex
// only accepted `- [ ] **[Owner]**: task` and could not read the format
// the model actually emitted. Something unparseable rendered as
// something absent. These states keep the three cases apart: nothing to
// read, could not read it, read it and every owner is a group.
const FOLLOW_UP_EMPTY_TITLES: Record<string, string> = {
  no_action_items: "No action items to draft from",
  unreadable_format: "Couldn't read the action-item format",
  generic_owners_only: "No individual owners to write to",
  unsupported_platform: "Follow-up drafts aren't available on this platform",
};

// Field repro 2026-08-14: the user clicked Process twice in 15 seconds
// because nothing told them a click was premature — the finalize
// subprocess (WAV merge + echo cancellation) was still running. Every
// AI action button shows this same tooltip while finalize_status is
// "finalizing" OR "queued" (2026-08 serialized finalize — waiting
// behind another finalize job) instead of just going quietly disabled.
// Kept deliberately state-agnostic (rather than branching on isQueued)
// since it's a terse hover tooltip, not the overview-tab banner, which
// does spell out the queued/running distinction.
// Also named echo cancellation unconditionally until 2026-08-20 (see
// sessions-view.tsx's finalize banner for the field report). This one
// is a terse tooltip on a disabled button rather than the progress
// banner, so it drops the claim entirely instead of branching: the
// user needs to know the button will work shortly, not which step is
// running. Saying nothing is honest; naming a step that may not be
// running is not.
const FINALIZING_BUTTON_TOOLTIP =
  "This recording's audio is still finalizing (or queued behind another " +
  "finalize job) — try again once it's done.";

// Same shape as above, one window earlier: a session that hasn't been
// stopped yet has no WAV at all. Says "stop it first" rather than
// "try again", because waiting alone will never make this one work.
const LIVE_RECORDING_BUTTON_TOOLTIP =
  "This session is still recording — stop it first, then its audio can " +
  "be played and processed.";

// Every tab this dialog actually renders a panel for. A caller deep-
// linking to a tab outside this set used to leave Radix with an active
// value matching no `TabsContent`, which renders NOTHING: a dialog with
// a fully populated tab strip and a blank body, and no error anywhere.
//
// Field report 2026-08-27: Insights → Open Loops asked for
// "commitments" and "follow_ups", neither of which exists here, so two
// of its three sections opened an empty dialog while the third (which
// happened to pass "decisions") worked — the confusing part of the
// report, and the reason this normalises rather than trusting callers.
// backend/tests/test_session_dialog_tab_targets.py cross-checks every
// call site against this list so a wrong name fails CI, not the user.
const VALID_TABS = [
  "overview", "notes", "transcript", "speakers", "screenshots",
  "copilot", "summary", "actions", "decisions", "requirements",
] as const;

function normalizeTab(name: string | undefined): string {
  return (VALID_TABS as readonly string[]).includes(name || "")
    ? (name as string)
    : "overview";
}

export function SessionDetailDialog({
  sessionId, open, onOpenChange, onChanged,
  initialTab = "overview", existingClients = [], projectsByClient = {},
}: Props) {
  const [templateNames, setTemplateNames] = useState<string[]>(FALLBACK_TEMPLATES);
  useEffect(() => {
    if (!open) return;
    api.getTemplates()
      .then((ts) => setTemplateNames(ts.map((t) => t.name)))
      .catch(() => { /* keep fallback */ });
  }, [open]);
  const [session, setSession] = useState<SessionFull | null>(null);
  const [loading, setLoading] = useState(false);
  const [processing, setProcessing] = useState<string | null>(null);
  const [tab, setTab] = useState(() => normalizeTab(initialTab));
  // Resolved backend origin for direct media URLs (audio player,
  // screenshots). MUST come from getBaseUrl() — the backend port is
  // OS-picked at app startup, so any hardcoded 127.0.0.1:17645 points
  // at a dead port in the packaged app.
  const [baseUrl, setBaseUrl] = useState("");
  // <audio src> can't carry headers — token rides as a query suffix.
  const [authQ, setAuthQ] = useState("");
  useEffect(() => {
    api.getBaseUrl().then(setBaseUrl).catch(() => {});
    api.authQuery().then(setAuthQ).catch(() => {});
  }, []);

  // While an async backend job is running (process / summarize / extract),
  // show the shared status poll's `current_status` strings like
  // "Transcribing…" / "Identifying speakers…" as a subtle status line
  // under the dialog header. Without this the user just sees a spinner
  // with no idea what step is running or whether the backend is alive.
  const { status: recorder, reachable } = useRecordingStatus();
  const processingStatus = processing && reachable
    ? recorder?.current_status ?? "" : "";

  // Is THIS session the one being recorded right now? `audio_path` is
  // stamped at start_recording, before a single byte exists, and
  // `finalize_status` stays null until stop — so neither field can tell
  // "still recording" apart from "finished, and the audio really is
  // gone". Only /recording/status knows the difference.
  //
  // Field repro 2026-08-25: without this the <audio> below renders
  // against a URL that 404s (the player shows a bare "Error") and the AI
  // actions stay enabled, so Process fails with the generic "audio file
  // is missing — moved, deleted, or not yet synced down from the cloud"
  // message. During a meeting that is recording perfectly, that reads as
  // data loss, and the natural next move — stop and restart — is exactly
  // the one that would lose the meeting.
  // While the backend can't be reached this is not claimed.
  const isLiveRecording = reachable && !!sessionId
    && !!recorder?.is_recording && recorder.session_id === sessionId;

  // Editable state
  const [displayName, setDisplayName] = useState("");
  const [client, setClient] = useState("");
  const [project, setProject] = useState("");
  const [template, setTemplate] = useState("General");
  const [notes, setNotes] = useState("");
  const [dirty, setDirty] = useState(false);

  // One line explaining how the Client field got its value — or why an
  // auto-recorded meeting came back with none. The backend resolves the
  // client at record-start (services/client_resolution_service.py) and
  // stamps the method + a human-readable reason onto the session; this
  // just renders it. "ambiguous" is the important one: it means two
  // different clients matched the meeting title and the backend refused
  // to guess, which the user needs told, because a wrongly-tagged
  // session silently files a client conversation under another client
  // (and the export worker copies it into that client's folder).
  const clientSourceHint = useMemo(() => {
    const source = session?.client_source;
    if (!source) return "";  // user-typed, or predates auto-tagging
    const detail = session?.client_source_detail || "";
    switch (source) {
      case "subject_match":
        return `Auto-tagged from the meeting title. ${detail}`.trim();
      case "domain_history":
        return `Auto-tagged from attendee email domains. ${detail}`.trim();
      case "ambiguous":
        return `Left untagged on purpose. ${detail}`.trim();
      case "none":
        return "Auto-record could not identify a client for this meeting.";
      default:
        return detail;
    }
  }, [session?.client_source, session?.client_source_detail]);

  // Outlook Web compose links from the most recent follow-up run.
  // Populated only when the backend returns artifact "compose_link"
  // (calendar_source "extension" — the user has no usable desktop mail
  // client, which is why they set it). These are URLs and nothing more:
  // nothing has been written to a mailbox, so they have to stay on
  // screen until the user has opened them. The app deliberately does
  // not open them itself — ten compose tabs at once is worse than the
  // behaviour this replaced.
  const [composeLinks, setComposeLinks] = useState<ComposeLink[]>([]);
  const [composeMessage, setComposeMessage] = useState("");

  useEffect(() => {
    if (!open || !sessionId) return;
    // Another meeting can be opened before this one has arrived. Its
    // answer must not then fill the form that saves to the other.
    let current = true;
    setLoading(true);
    // Only blank out the session if we're switching to a different id —
    // when the dialog just re-opens or `reload()` runs, keep the last
    // payload visible so the user doesn't see a flash of empty state.
    setSession((prev) => (prev && prev.session_id === sessionId ? prev : null));
    api.getSessionFull(sessionId)
      .then((s) => {
        if (!current) return;
        setSession(s);
        setDisplayName(s.display_name || "");
        setClient(s.client || "");
        setProject(s.project || "");
        setTemplate(s.template || "General");
        setNotes(s.notes || "");
        setDirty(false);
        // Links belong to one run of one session. Carrying them across
        // a session switch would put someone else's follow-ups in front
        // of the user under this session's heading.
        setComposeLinks([]);
        setComposeMessage("");
      })
      .catch((e) => { if (current) toast.error(`Could not load session: ${e}`); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
    // Only refetch when session id changes or dialog opens — NOT on tab changes
  }, [sessionId, open]);

  useEffect(() => {
    // Sync tab selection when caller changes initialTab while dialog is open
    if (open) setTab(normalizeTab(initialTab));
  }, [initialTab, open]);

  // A run can end after another meeting was opened. Its result belongs to
  // the meeting it was started for.
  const shownId = useRef(sessionId);
  useEffect(() => { shownId.current = sessionId; }, [sessionId]);
  const stillShown = () => shownId.current === sessionId;
  const reload = async () => {
    if (!sessionId) return;
    const s = await api.getSessionFull(sessionId);
    if (stillShown()) setSession(s);
  };

  // The background pipeline is already on this meeting (it just stopped
  // recording, or was just imported): say so instead of offering
  // Process, and refresh when it finishes. Offering Process here is how
  // an imported video got transcribed twice (field log 2026-10-02).
  const backgroundRun = !!session?.processing_now;
  useEffect(() => {
    if (!open || !backgroundRun || !sessionId) return;
    let cancelled = false;
    const id = setInterval(async () => {
      try {
        const s = await api.getSessionFull(sessionId);
        if (cancelled) return;
        setSession(s);
        if (!s.processing_now) {
          onChanged?.();
          toast.success("Processing finished", {
            description: "Transcript, speakers and summary are ready.",
          });
        }
      } catch {
        // Backend busy mid-run — try again next tick.
      }
    }, 5000);
    return () => { cancelled = true; clearInterval(id); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, backgroundRun, sessionId]);

  // FINALIZE-IN-PROGRESS (field repro 2026-08-14): a session mid-finalize
  // has no transcript/audio yet for a specific, temporary reason — not
  // because anything is wrong. `isFinalizing` gates the AI action
  // buttons and swaps the audio player for a "processing" placeholder;
  // `finalizeFailed` surfaces the recorded reason instead of a generic
  // error the next time the user clicks Process.
  //
  // `isQueued` (2026-08 serialized finalize, see backend utils/
  // finalize_gate.py) is the narrower "waiting behind another finalize
  // job, hasn't started yet" sub-state — `isFinalizing` deliberately
  // includes it (same buttons-disabled / same poll-for-completion
  // behavior) but the banner text below reads `isQueued` separately so
  // it can say "waiting", not "still finalizing", while the wait is
  // what's actually happening.
  const isQueued = session?.finalize_status === "queued";
  const isFinalizing =
    session?.finalize_status === "finalizing" || isQueued;
  const finalizeFailed = session?.finalize_status === "failed";
  // "The audio isn't ready yet" covers two distinct windows: finalize
  // running (post-stop) and the recording still being in progress.
  // Buttons treat them identically; only the tooltip differs.
  const actionsBlocked = isFinalizing || isLiveRecording;
  const blockedTooltip = isLiveRecording
    ? LIVE_RECORDING_BUTTON_TOOLTIP
    : FINALIZING_BUTTON_TOOLTIP;
  const finalizeElapsedLabel = (() => {
    if (!isFinalizing || !session?.finalize_started_at) return null;
    const startedMs = new Date(session.finalize_started_at).getTime();
    if (Number.isNaN(startedMs)) return null;
    // eslint-disable-next-line react-hooks/purity -- the time so far, redrawn by the poll below
    const elapsedS = Math.max(0, Math.round((Date.now() - startedMs) / 1000));
    return formatDuration(elapsedS);
  })();

  // Poll while finalize is in progress so the dialog picks up completion
  // on its own — same technique as the `processing` status poller above
  // (setInterval + a `cancelled` guard torn down on cleanup), just
  // watching the session's own finalize_status instead of the shared
  // /recording/status mailbox. The user does not need to close and
  // reopen the dialog once the (multi-minute, AEC-enabled) finalize
  // subprocess finishes.
  useEffect(() => {
    if (!isFinalizing || !sessionId) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const s = await api.getSessionFull(sessionId);
        if (cancelled) return;
        setSession(s);
        if (s.finalize_status !== "finalizing" && s.finalize_status !== "queued") {
          // Transitioned to done or failed (queued -> finalizing is
          // still in-flight, not a completion) — tell the parent
          // (sessions list / sidebar) to refresh too, same as every
          // other AI-action completion in this dialog does via
          // onChanged().
          onChanged?.();
          if (s.finalize_status === "failed") {
            toast.error("Finalizing this recording's audio failed", {
              description: s.finalize_error || undefined,
            });
          } else {
            toast.success("Recording finalized — ready to process");
          }
        }
      } catch {
        // Backend hiccup mid-finalize — try again next tick.
      }
    };
    const id = setInterval(tick, 4000);
    return () => { cancelled = true; clearInterval(id); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isFinalizing, sessionId]);

  const runProcess = async () => {
    if (!sessionId) return;
    setProcessing("process");
    try {
      await api.processSession(sessionId);
      await reload();
      onChanged?.();
      toast.success("Transcribed + speakers identified");
      if (stillShown()) setTab("transcript");
    } catch (e) {
      toast.error(`Process failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setProcessing(null);
    }
  };

  const runSummarize = async () => {
    if (!sessionId) return;
    setProcessing("summarize");
    try {
      await api.summarize(sessionId, template);
      await reload();
      onChanged?.();
      toast.success("Summary ready");
      if (stillShown()) setTab("summary");
    } catch (e) {
      toast.error(`Summarize failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setProcessing(null);
    }
  };

  const runExtract = async (
    kind: "action_items" | "requirements" | "decisions",
    label: string,
    targetTab: string
  ) => {
    if (!sessionId) return;
    setProcessing(kind);
    try {
      const fn = kind === "action_items" ? api.actionItems
        : kind === "requirements" ? api.requirements
        : api.decisions;
      await fn(sessionId);
      await reload();
      onChanged?.();
      toast.success(`${label} extracted`);
      if (stillShown()) setTab(targetTab);
    } catch (e) {
      toast.error(`${label} failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setProcessing(null);
    }
  };

  const saveTags = async () => {
    if (!sessionId) return;
    try {
      await api.patchSession(sessionId, {
        display_name: displayName,
        client, project, template, notes,
      });
      // If the user typed a brand-new client name (one not already in
      // the existingClients list passed down from the page), persist it
      // to client_configs.json so it shows up alongside the configured
      // clients and syncs across devices. Fire-and-forget; the tag
      // itself is already saved on the session JSON above.
      const trimmedClient = (client || "").trim();
      if (trimmedClient) {
        const knownKeys = new Set(
          existingClients.map((c) => c.trim().toLowerCase()).filter(Boolean));
        if (!knownKeys.has(trimmedClient.toLowerCase())) {
          api.setClientConfig(trimmedClient, { export_folder: "" })
            .catch((e) => console.warn("Could not persist new client", trimmedClient, e));
        }
      }
      toast.success("Saved");
      if (stillShown()) setDirty(false);
      await reload();
      onChanged?.();
    } catch (e) {
      toast.error(`Save failed: ${e instanceof Error ? e.message : e}`);
    }
  };

  const runFollowUpDrafts = async () => {
    if (!sessionId || !session) return;
    setProcessing("follow_up_drafts");
    const toastId = toast.loading("Preparing follow-up drafts…");
    try {
      // If action items haven't been extracted yet, do that first. The
      // drafter prefers this session's tracked commitments (which carry a
      // real owner field), but falls back to parsing the action_items
      // markdown — and a session with neither has nothing to draft from.
      // Running extraction inline means one click does the whole thing.
      if (!session.action_items) {
        toast.loading("Extracting action items…", { id: toastId });
        await api.actionItems(sessionId);
        await reload();
        onChanged?.();
      }

      toast.loading("Drafting emails with Claude…", { id: toastId });
      const r = await api.followUpDrafts(sessionId);
      // Two artifact kinds, and they are NOT the same thing. Under
      // calendar_source "extension" the backend contacts no mail client
      // at all (that setting says "never contacts Outlook", and the
      // drafting path used to break the promise the calendar path
      // keeps) and returns Outlook Web compose URLs instead. A compose
      // link is not a saved draft: nothing is in any mailbox, and
      // saying "drafts created" about one would be the same overclaim
      // the unaddressed/unverified counts above exist to stop.
      if (r.artifact === "compose_link") {
        if (!stillShown() && (r.compose_links ?? []).length > 0) {
          toast.info("Follow-up emails were not kept", {
            id: toastId,
            description: "The meeting was closed while they were prepared. "
              + "Open that meeting again to prepare them.",
          });
          return;
        }
        if (stillShown()) {
          setComposeLinks(r.compose_links ?? []);
          setComposeMessage(r.message || "");
        }
        if ((r.compose_links ?? []).length > 0) {
          const n = r.compose_links.length;
          const stuck = r.unaddressed ?? 0;
          const title =
            `${n} follow-up email${n === 1 ? "" : "s"} ready to open` +
            (stuck > 0 ? ` — ${stuck} need${stuck === 1 ? "s" : ""} a recipient` : "");
          (stuck > 0 ? toast.warning : toast.success)(title, {
            id: toastId,
            description: r.message,
          });
        } else {
          toast.info(FOLLOW_UP_EMPTY_TITLES[r.state] ?? "No follow-up emails prepared", {
            id: toastId,
            description: r.message || undefined,
          });
        }
      } else if (r.drafts_created > 0) {
        // Field repro 2026-08-19 (same session as the parser bug above):
        // "created 10 of 10 drafts", HTTP 200 — and nine of the ten had
        // no email address, because the GAL was handed bare first names.
        // The user opened Outlook to ten drafts they could not send. On
        // top of that, `mail.Save()` names no folder, so the drafts were
        // not even in the mailbox they were looking at. So this toast
        // now leads with what needs doing and always says where the
        // drafts are: `r.message` is assembled backend-side (one source
        // of truth, tested there) and carries the folder, the account
        // and the unaddressed count.
        const stuck = r.unaddressed ?? 0;
        const title =
          stuck > 0
            ? `${r.drafts_created} draft${r.drafts_created === 1 ? "" : "s"} created — ${stuck} need${stuck === 1 ? "s" : ""} a recipient`
            : `${r.drafts_created} Outlook draft${r.drafts_created === 1 ? "" : "s"} created`;
        const description =
          (r.source === "commitments"
            ? "Owners came from this session's tracked commitments. "
            : "") +
          (r.message ||
            "Check your Drafts folder in Classic Outlook.");
        // A run with unsendable drafts is not a plain success — saying
        // so in the toast's colour is the cheapest way to stop the user
        // assuming the work is done.
        (stuck > 0 ? toast.warning : toast.success)(title, {
          id: toastId,
          description,
        });
      } else {
        // Three distinct empty states, three distinct messages. They used
        // to be one toast that blamed the model for not attributing
        // owners — which was wrong whenever the real problem was that we
        // could not read the format it produced.
        toast.info(FOLLOW_UP_EMPTY_TITLES[r.state] ?? "No follow-up drafts created", {
          id: toastId,
          description: r.message || undefined,
        });
      }
    } catch (e) {
      toast.error(
        `Follow-up drafts failed: ${e instanceof Error ? e.message : e}`,
        { id: toastId },
      );
    } finally {
      setProcessing(null);
    }
  };

  const hasTranscript = session && session.segments && session.segments.length > 0;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-5xl w-[95vw] h-[85vh] flex flex-col p-0 gap-0">
        <DialogHeader className="px-6 py-4 border-b">
          <DialogTitle className="text-lg">
            {loading ? <Loader2 className="h-5 w-5 animate-spin inline" />
              : session?.display_name || "Session"}
          </DialogTitle>
          {session && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground mt-1">
              <span>
                {session.started_at ? new Date(session.started_at).toLocaleString() : "—"}
              </span>
              {session.client && <><span>·</span><Badge variant="outline" className="text-[10px]">{session.client}</Badge></>}
              {session.project && <><span>·</span><Badge variant="outline" className="text-[10px]">{session.project}</Badge></>}
              <span>·</span>
              <span>
                {formatDuration(
                  session.started_at && session.ended_at
                    ? Math.round((new Date(session.ended_at).getTime() -
                        new Date(session.started_at).getTime()) / 1000)
                    : 0
                )}
              </span>
            </div>
          )}
        </DialogHeader>

        {loading && !session ? (
          <div className="flex-1 flex items-center justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : session && (
          <Tabs value={tab} onValueChange={setTab} className="flex-1 flex flex-col min-h-0">
            <div className="px-6 pt-3 border-b">
              {tab !== "speakers" && session.summary
                && countUnnamed(session.speakers) > 0 && (
                <p className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
                  {countUnnamed(session.speakers) === 1
                    ? "1 speaker has no name yet."
                    : `${countUnnamed(session.speakers)} speakers have no name yet.`}
                  <button type="button" className="underline" onClick={() => setTab("speakers")}>
                    Name them
                  </button>
                </p>
              )}
              <TabsList variant="line" className="h-auto gap-1 p-0">
                <TabsTrigger value="overview">Overview</TabsTrigger>
                <TabsTrigger value="notes">
                  <StickyNote className="h-3.5 w-3.5 mr-1" />
                  Notes {notes && <span className="ml-1 text-[10px] text-muted-foreground">•</span>}
                </TabsTrigger>
                <TabsTrigger value="transcript" disabled={!hasTranscript}>
                  Transcript {hasTranscript && <span className="ml-1 text-muted-foreground">({session.segments.length})</span>}
                </TabsTrigger>
                <TabsTrigger value="speakers" disabled={Object.keys(session.speakers).length === 0}>
                  Speakers {countPeople(session.speakers) > 0 && <span className="ml-1 text-muted-foreground">({countPeople(session.speakers)})</span>}
                </TabsTrigger>
                <TabsTrigger
                  value="screenshots"
                  disabled={(session.screenshots?.length ?? 0) === 0}
                >
                  <ImageIcon className="h-3.5 w-3.5 mr-1" />
                  Screenshots {(session.screenshots?.length ?? 0) > 0 && (
                    <span className="ml-1 text-muted-foreground">
                      ({session.screenshots?.length})
                    </span>
                  )}
                </TabsTrigger>
                <TabsTrigger
                  value="copilot"
                  disabled={(session.copilot_ticks?.length ?? 0) === 0
                    && (session.copilot_board?.length ?? 0) === 0}
                >
                  <Sparkles className="h-3.5 w-3.5 mr-1" />
                  Co-Pilot {(session.copilot_ticks?.length ?? 0) > 0 && (
                    <span className="ml-1 text-muted-foreground">
                      ({session.copilot_ticks?.length})
                    </span>
                  )}
                </TabsTrigger>
                <TabsTrigger value="summary" disabled={!session.summary}>Summary</TabsTrigger>
                <TabsTrigger value="actions" disabled={!session.action_items}>Actions</TabsTrigger>
                <TabsTrigger value="decisions" disabled={!session.decisions}>Decisions</TabsTrigger>
                <TabsTrigger value="requirements" disabled={!session.requirements}>Requirements</TabsTrigger>
              </TabsList>
            </div>

            <ScrollArea className="flex-1 min-h-0">
              <div className="p-6 min-w-0 max-w-full break-words">
                <TabsContent value="overview" className="mt-0 space-y-6">
                  <CatchUpCard
                    session={session}
                    onMade={async () => { await reload(); onChanged?.(); }}
                  />
                  <CallRecapCard recap={session.live_recap} />
                  {isFinalizing && (
                    <div
                      className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300 text-xs px-3 py-2.5"
                      role="status"
                    >
                      <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0 mt-0.5" />
                      <span>
                        {isQueued ? (
                          <>
                            Waiting behind another finalize job that&apos;s
                            currently running
                            {finalizeElapsedLabel ? ` (queued for ${finalizeElapsedLabel})` : ""}.
                            {" "}This recording&apos;s own finalize will start
                            as soon as that one finishes.
                          </>
                        ) : (
                          <>
                            Still finalizing this recording
                            {finalizeElapsedLabel ? ` (running for ${finalizeElapsedLabel})` : ""}.
                            {session.finalize_aec_requested && (
                              <>
                                {" "}Echo cancellation is enabled, which can make this
                                step take several minutes for longer meetings.
                              </>
                            )}
                          </>
                        )}
                        {" "}No data has been lost — this page will update on
                        its own when it&apos;s done; feel free to navigate
                        away and come back.
                      </span>
                    </div>
                  )}
                  {finalizeFailed && (
                    <div
                      className="flex items-start gap-2 rounded-md border border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300 text-xs px-3 py-2.5"
                      role="alert"
                    >
                      <span aria-hidden className="font-bold leading-none mt-0.5">⚠</span>
                      <span>
                        Finalizing this recording&apos;s audio failed
                        {session.finalize_error ? `: ${session.finalize_error}` : "."}
                      </span>
                    </div>
                  )}
                  {[
                    session.capture_warning,
                    session.audio_integrity_warning,
                    session.processing_error
                      && `${session.processing_error} Click Process to try again.`,
                    session.sync_warning,
                  ].filter(Boolean).map((text) => (
                    <div
                      key={text}
                      className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300 text-xs px-3 py-2.5"
                      role="status"
                    >
                      <span aria-hidden className="font-bold leading-none mt-0.5">⚠</span>
                      <span>{text}</span>
                    </div>
                  ))}
                  {isLiveRecording && (
                    <div
                      className="flex items-start gap-2 rounded-md border border-blue-500/30 bg-blue-500/10 text-blue-800 dark:text-blue-300 text-xs px-3 py-2.5"
                      role="status"
                    >
                      <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0 mt-0.5" />
                      <span>
                        This session is still recording. Its audio is written
                        to disk when you stop it, so there&apos;s nothing to
                        play or process yet — nothing is missing. Stop the
                        recording to get the transcript and summary.
                      </span>
                    </div>
                  )}
                  {/* Only attempt playback once finalize is neither
                      running nor known to have failed — audio_path is
                      stamped at start_recording (before any bytes exist)
                      so its mere presence never proves the file is
                      actually there yet. A 0:00/0:00 player reads as an
                      empty recording; showing the banners above instead
                      is the honest version of that state. */}
                  {session.audio_path && baseUrl && !isFinalizing && !finalizeFailed
                    && !isLiveRecording && (
                    <div className="space-y-2">
                      <Label className="text-xs uppercase tracking-wider text-muted-foreground">Recording</Label>
                      <audio
                        controls
                        preload="metadata"
                        className="w-full"
                        src={`${baseUrl}/sessions/${sessionId}/audio${authQ}`}
                      >
                        Your browser doesn&apos;t support audio playback.
                      </audio>
                    </div>
                  )}
                  {(session.finalize_duration_s != null || session.aec_outcome?.requested) && (
                    <div className="text-[11px] text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1">
                      {session.finalize_duration_s != null && (
                        <span title="WAV merge + optional echo cancellation, tracked separately from the recording window so a slow post-process never reads as missing audio.">
                          Finalize: {session.finalize_duration_s < 60
                            ? `${session.finalize_duration_s.toFixed(1)}s`
                            : `${(session.finalize_duration_s / 60).toFixed(1)}m`}
                        </span>
                      )}
                      {session.aec_outcome?.requested && (
                        <span
                          title={[
                            session.aec_outcome.reason ? `reason: ${session.aec_outcome.reason}` : null,
                            session.aec_outcome.erle_db != null ? `ERLE: ${session.aec_outcome.erle_db.toFixed(1)} dB` : null,
                            session.aec_outcome.residual_delay_ms != null ? `residual delay: ${session.aec_outcome.residual_delay_ms.toFixed(0)} ms` : null,
                          ].filter(Boolean).join(" · ")}
                        >
                          Echo cancellation:{" "}
                          {session.aec_outcome.accepted === true
                            ? "applied"
                            : session.aec_outcome.accepted === false
                              ? (session.aec_outcome.reason ? `not applied (${session.aec_outcome.reason})` : "not applied")
                              : "outcome unknown (no decision returned)"}
                        </span>
                      )}
                    </div>
                  )}
                  <div className="space-y-2">
                    <Label>Meeting Name</Label>
                    <Input
                      value={displayName}
                      onChange={(e) => { setDisplayName(e.target.value); setDirty(true); }}
                      autoComplete="off"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>Template</Label>
                    <Select value={template} onValueChange={(v) => { if (v) { setTemplate(v); setDirty(true); } }}>
                      <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {templateNames.map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <Label>Client</Label>
                      <Input
                        list="detail-clients-list"
                        value={client}
                        onChange={(e) => { setClient(e.target.value); setDirty(true); }}
                        autoComplete="off"
                      />
                      <datalist id="detail-clients-list">
                        {existingClients.map((c) => <option key={c} value={c} />)}
                      </datalist>
                      {/* Where an auto-recorded session's client came
                          from — or why it deliberately has none. An
                          auto-applied value with no explanation is one
                          the user has to re-verify by hand, which is the
                          manual step this feature exists to remove. Only
                          shown until they edit the field: saving clears
                          the provenance backend-side, because the label
                          would then be describing a value the user
                          overrode. */}
                      {!dirty && clientSourceHint && (
                        <p className="text-xs text-muted-foreground">
                          {clientSourceHint}
                        </p>
                      )}
                    </div>
                    <div className="space-y-2">
                      <Label>Project</Label>
                      <Input
                        list="detail-projects-list"
                        value={project}
                        onChange={(e) => { setProject(e.target.value); setDirty(true); }}
                        autoComplete="off"
                      />
                      <datalist id="detail-projects-list">
                        {(projectsByClient[client.trim().toLowerCase()] || []).map((p) => (
                          <option key={p} value={p} />
                        ))}
                      </datalist>
                    </div>
                  </div>
                  {dirty && (
                    <Button onClick={saveTags}>
                      <Save className="h-4 w-4 mr-2" />
                      Save Changes
                    </Button>
                  )}

                  <div className="pt-4 border-t space-y-3">
                    <Label className="text-xs uppercase tracking-wider text-muted-foreground">AI Actions</Label>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant={hasTranscript ? "outline" : "default"}
                        size="sm"
                        onClick={runProcess}
                        disabled={processing !== null || actionsBlocked || backgroundRun}
                        title={backgroundRun
                          ? "Already processing in the background — this updates when it finishes."
                          : actionsBlocked ? blockedTooltip : undefined}
                      >
                        {processing === "process" || backgroundRun
                          ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" />
                          : <Cog className="h-3.5 w-3.5 mr-2" />}
                        {backgroundRun
                          ? "Processing in the background…"
                          : hasTranscript ? "Re-process" : "Process"}
                      </Button>
                      <Button
                        variant="outline" size="sm"
                        onClick={runSummarize}
                        disabled={!hasTranscript || processing !== null || actionsBlocked}
                        title={actionsBlocked ? blockedTooltip : undefined}
                      >
                        {processing === "summarize" ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : <Sparkles className="h-3.5 w-3.5 mr-2" />}
                        Summarize
                      </Button>
                      <Button
                        variant="outline" size="sm"
                        onClick={() => runExtract("action_items", "Action items", "actions")}
                        disabled={!hasTranscript || processing !== null || actionsBlocked}
                        title={actionsBlocked ? blockedTooltip : undefined}
                      >
                        {processing === "action_items" ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : <ClipboardList className="h-3.5 w-3.5 mr-2" />}
                        Action Items
                      </Button>
                      <Button
                        variant="outline" size="sm"
                        onClick={() => runExtract("decisions", "Decisions", "decisions")}
                        disabled={!hasTranscript || processing !== null || actionsBlocked}
                        title={actionsBlocked ? blockedTooltip : undefined}
                      >
                        {processing === "decisions" ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : <Target className="h-3.5 w-3.5 mr-2" />}
                        Decisions
                      </Button>
                      <Button
                        variant="outline" size="sm"
                        onClick={() => runExtract("requirements", "Requirements", "requirements")}
                        disabled={!hasTranscript || processing !== null || actionsBlocked}
                        title={actionsBlocked ? blockedTooltip : undefined}
                      >
                        {processing === "requirements" ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : <FileText className="h-3.5 w-3.5 mr-2" />}
                        Requirements
                      </Button>
                      <Button
                        variant="outline" size="sm"
                        onClick={runFollowUpDrafts}
                        disabled={!hasTranscript || processing !== null || actionsBlocked}
                        title={actionsBlocked
                          ? blockedTooltip
                          : hasTranscript
                            // Deliberately does not promise an Outlook
                            // draft: under calendar_source "extension"
                            // no mail client is contacted at all and the
                            // result is a set of compose links instead.
                            ? (session.action_items
                                ? "Draft a follow-up email per attendee with their action items"
                                : "Extract action items + draft follow-up emails (one click)")
                            : "Run Process first — need a transcript before drafting emails"}
                      >
                        {processing === "follow_up_drafts"
                          ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" />
                          : <Mail className="h-3.5 w-3.5 mr-2" />}
                        Draft follow-up emails
                      </Button>
                    </div>
                    {composeLinks.length > 0 && (
                      <div className="space-y-2 rounded-md border p-3">
                        <div className="flex items-center justify-between gap-2">
                          <Label className="text-xs uppercase tracking-wider text-muted-foreground">
                            Follow-up emails — compose links
                          </Label>
                          <Button
                            variant="ghost" size="sm" className="h-7 text-xs"
                            onClick={() => { setComposeLinks([]); setComposeMessage(""); }}
                            title="Dismiss this list"
                          >
                            <X className="h-3.5 w-3.5 mr-1" />
                            Dismiss
                          </Button>
                        </div>
                        {/* The one string that has to be read. It is
                            assembled backend-side (one source of truth,
                            tested there) and its whole job is to stop
                            these being mistaken for saved drafts. */}
                        <p className="text-xs text-muted-foreground">
                          {composeMessage}
                        </p>
                        <div className="space-y-1.5">
                          {composeLinks.map((link, i) => (
                            <div
                              key={`${link.owner}-${i}`}
                              className="flex items-center justify-between gap-3 rounded-md border px-3 py-2"
                            >
                              <div className="min-w-0 space-y-0.5">
                                <div className="flex items-center gap-2 text-sm">
                                  <span className="truncate">
                                    {link.display_name || link.owner}
                                  </span>
                                  {link.truncated && (
                                    <Badge variant="outline" className="text-[10px]">
                                      shortened in link
                                    </Badge>
                                  )}
                                </div>
                                {/* An empty To: is a fact about this
                                    row, not a footnote — the compose
                                    window opens either way and the user
                                    types the address in. */}
                                <div className="truncate text-xs text-muted-foreground">
                                  {link.address || "no address — opens with an empty To:"}
                                </div>
                              </div>
                              <div className="flex shrink-0 items-center gap-1">
                                <CopyButton text={link.body} label="Copy full body" />
                                <Button
                                  variant="outline" size="sm" className="h-7 text-xs"
                                  onClick={() => openExternal(link.url)}
                                  title="Open a prefilled compose window in Outlook Web"
                                >
                                  <Mail className="h-3.5 w-3.5 mr-1" />
                                  Open
                                </Button>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                    {processing && (
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        <span>
                          {processingStatus || "Working…"}
                        </span>
                      </div>
                    )}
                  </div>
                </TabsContent>

                <TabsContent value="notes" className="mt-0 space-y-3">
                  <div className="space-y-2">
                    <Label className="text-xs uppercase tracking-wider text-muted-foreground">
                      Your session notes
                    </Label>
                    <p className="text-xs text-muted-foreground">
                      Things the transcript doesn&apos;t capture — hallway context,
                      reminders to yourself, commitments you made off-mic, follow-ups
                      you don&apos;t want to forget. Claude reads these when it generates
                      the summary, action items, decisions, and requirements. Re-run
                      any extraction to pick up edits.
                    </p>
                    <textarea
                      value={notes}
                      onChange={(e) => { setNotes(e.target.value); setDirty(true); }}
                      placeholder="e.g. Jane mentioned off-call that legal needs the SOW by Friday. I need to circle back with Hooli on pricing next week."
                      className="w-full min-h-[320px] rounded-md border border-input bg-background px-3 py-2 text-sm font-mono leading-relaxed focus:outline-none focus:ring-1 focus:ring-ring resize-y"
                    />
                    <div className="flex items-center justify-between text-xs text-muted-foreground">
                      <span>{notes.length.toLocaleString()} characters</span>
                      {dirty && (
                        <Button size="sm" onClick={saveTags}>
                          <Save className="h-3.5 w-3.5 mr-2" />
                          Save notes
                        </Button>
                      )}
                    </div>
                  </div>
                </TabsContent>

                <TabsContent value="transcript" className="mt-0">
                  <TranscriptView session={session} />
                </TabsContent>

                <TabsContent value="speakers" className="mt-0">
                  <VoiceLearningNote session={session} />
                  <SpeakersView
                    session={session}
                    onRenamed={async () => { await reload(); onChanged?.(); }}
                  />
                </TabsContent>

                <TabsContent value="screenshots" className="mt-0">
                  <ScreenshotsView session={session} />
                </TabsContent>

                <TabsContent value="copilot" className="mt-0">
                  <CoPilotFollowUpsView session={session} />
                  <CoPilotTicksView session={session} />
                </TabsContent>

                <TabsContent value="summary" className="mt-0">
                  <MarkdownBlock content={session.summary || ""} />
                </TabsContent>

                <TabsContent value="actions" className="mt-0">
                  <MarkdownBlock content={session.action_items || ""} />
                </TabsContent>

                <TabsContent value="decisions" className="mt-0">
                  <MarkdownBlock content={session.decisions || ""} />
                </TabsContent>

                <TabsContent value="requirements" className="mt-0">
                  <MarkdownBlock content={session.requirements || ""} />
                </TabsContent>
              </div>
            </ScrollArea>
          </Tabs>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ScreenshotsView({ session }: { session: SessionFull }) {
  const shots = session.screenshots ?? [];
  const [baseUrl, setBaseUrl] = useState<string>("");
  // <img src> can't carry headers — token rides as a query suffix.
  const [authQ, setAuthQ] = useState("");
  // Index of the screenshot shown full-size in the lightbox; null = grid.
  const [zoomed, setZoomed] = useState<number | null>(null);

  useEffect(() => {
    // Images stream from the backend (dynamic port in production), same
    // approach as the audio player — never read local file paths from
    // the webview.
    api.getBaseUrl().then(setBaseUrl).catch(() => {});
    api.authQuery().then(setAuthQ).catch(() => {});
  }, []);

  if (shots.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No screenshots were captured during this meeting.
      </p>
    );
  }

  const srcFor = (i: number) =>
    `${baseUrl}/sessions/${session.session_id}/screenshots/${i}${authQ}`;

  // Slides from an imported video come with notes: each one beside what
  // was said while it was up. Anything else (screenshots taken while
  // recording) stays in the grid below.
  const notes = (session.slide_notes ?? []).filter((n) => shots.includes(n.path));
  const noted = new Set(notes.map((n) => n.path));
  const gridIdx = shots.map((_, i) => i).filter((i) => !noted.has(shots[i]));

  return (
    <div className="space-y-3">
      {notes.length > 0 && (
        <>
          <p className="text-xs text-muted-foreground">
            {notes.length} slide{notes.length !== 1 ? "s" : ""} from the
            recording, each with what was said while it was on screen. Written
            by AI from the transcript; also exported as slide notes with the
            meeting&apos;s other files.
          </p>
          <div className="space-y-3">
            {notes.map((n) => {
              const i = shots.indexOf(n.path);
              return (
                <div key={n.path} className="flex flex-col gap-3 rounded-lg border p-3 sm:flex-row">
                  <button
                    type="button"
                    onClick={() => setZoomed(i)}
                    className="shrink-0 overflow-hidden rounded-md border bg-muted/30 transition hover:ring-2 hover:ring-primary sm:w-56"
                    title="Click to enlarge"
                  >
                    {baseUrl && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={srcFor(i)} alt={`Slide ${n.slide}`}
                        className="h-32 w-full object-cover" loading="lazy" />
                    )}
                  </button>
                  <div className="min-w-0 flex-1 space-y-1.5 text-sm">
                    <div className="font-medium">
                      <span className="text-muted-foreground tabular-nums">
                        Slide {n.slide} · {formatClock(n.time_s)}
                      </span>
                      {n.title ? ` — ${n.title}` : ""}
                    </div>
                    {n.summary ? (
                      <p className="text-muted-foreground">{n.summary}</p>
                    ) : !n.discussed ? (
                      <p className="text-xs italic text-muted-foreground">Shown without discussion.</p>
                    ) : null}
                    {([["Points", n.points], ["Questions raised", n.questions],
                       ["Actions", n.actions]] as const).map(([label, items]) =>
                      items.length > 0 && (
                        <div key={label}>
                          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">{label}</div>
                          <ul className="ml-4 list-disc text-sm">
                            {items.map((x, k) => <li key={k}>{x}</li>)}
                          </ul>
                        </div>
                      ))}
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
      {gridIdx.length > 0 && (
      <>
      <p className="text-xs text-muted-foreground">
        {gridIdx.length} screenshot{gridIdx.length !== 1 ? "s" : ""} captured during
        this meeting. These are included as visual context when generating the
        summary, and stay with the recording for future reference.
      </p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {gridIdx.map((i) => (
          <button
            key={i}
            type="button"
            onClick={() => setZoomed(i)}
            className="group relative overflow-hidden rounded-lg border bg-muted/30 transition hover:ring-2 hover:ring-primary"
            title="Click to enlarge"
          >
            {baseUrl && (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={srcFor(i)}
                alt={`Screenshot ${i + 1}`}
                className="h-36 w-full object-cover"
                loading="lazy"
              />
            )}
            <span className="absolute bottom-1 right-1 rounded bg-black/60 px-1.5 py-0.5 text-[10px] text-white">
              {i + 1}
            </span>
          </button>
        ))}
      </div>
      </>
      )}

      {zoomed !== null && baseUrl && (
        <div
          className="fixed inset-0 z-[3000] flex items-center justify-center bg-black/80 p-6"
          onClick={() => setZoomed(null)}
          role="dialog"
          aria-modal="true"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={srcFor(zoomed)}
            alt={`Screenshot ${zoomed + 1}`}
            className="max-h-full max-w-full rounded-lg object-contain shadow-2xl"
          />
          <button
            type="button"
            onClick={() => setZoomed(null)}
            className="absolute right-4 top-4 rounded-full bg-white/10 p-2 text-white hover:bg-white/20"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
      )}
    </div>
  );
}

// The Co-Pilot's questions and follow-ups for this meeting, checked
// against the transcript after the call (backend/core/copilot_followups).
// Still-open items first: those are what's left to send the customer.
// Same content as the exported copilot_followups_<meeting>.md.
function CoPilotFollowUpsView({ session }: { session: SessionFull }) {
  const f = followUps(session.copilot_board);
  if (f.open.length + f.partly.length + f.answered.length === 0) return null;
  return (
    <div className="mb-4 space-y-3 rounded-lg border bg-card p-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-medium">Follow-ups</p>
          <p className="text-xs text-muted-foreground">
            {f.checked
              ? "The Co-Pilot's questions and asks, checked against the transcript. "
                + "Suggestions, not commitments — review before sending."
              : "Not checked against the transcript yet — process the meeting to see "
                + "which were answered."}
          </p>
        </div>
        {(f.open.length + f.partly.length) > 0 && (
          <CopyButton text={openAsText(f)} label="Copy open items" />
        )}
      </div>
      {f.open.length > 0 && (
        <FollowUpGroup title={f.checked ? "Still open" : "To check"} items={f.open} />
      )}
      {f.partly.length > 0 && (
        <FollowUpGroup title="Partly answered" items={f.partly} showAnswer />
      )}
      {f.answered.length > 0 && (
        <FollowUpGroup title="Answered during the call" items={f.answered} showAnswer />
      )}
    </div>
  );
}

function FollowUpGroup({
  title, items, showAnswer = false,
}: { title: string; items: CoPilotBoardItem[]; showAnswer?: boolean }) {
  return (
    <div className="space-y-1">
      <p className="text-[10px] uppercase tracking-wide text-muted-foreground">
        {title} ({items.length})
      </p>
      <ul className="space-y-1.5">
        {items.map((i) => (
          <li key={i.id} className="text-sm leading-snug">
            <span>{i.text}</span>
            {showAnswer && i.answer && (
              <span className="block text-xs text-muted-foreground">{i.answer}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

// Saved Live Co-Pilot ticks for a finished session. Mirrors the live
// panel's layout but reads from `session.copilot_ticks` (persisted on
// every tick during recording) instead of polling. Newest first so the
// last coaching pass is what the user sees on open — matches the in-
// call presentation.
function CoPilotTicksView({ session }: { session: SessionFull }) {
  const ticks = session.copilot_ticks ?? [];
  if (ticks.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No Co-Pilot ticks were recorded during this meeting.
      </p>
    );
  }
  const newestFirst = [...ticks].reverse();

  // Build an "all-ticks" plain-text dump for the header Copy button —
  // headed by section + timestamp, ordered newest-first the same way
  // the cards render. Empty sections skipped so the clipboard isn't
  // padded with blank headers.
  const allText = newestFirst.map((t) => {
    const generated = t.generated_at
      ? new Date(t.generated_at).toLocaleString()
      : "";
    const blocks: string[] = [];
    if (generated) blocks.push(`=== ${generated} ===`);
    const sections: Array<[string, string[] | undefined]> = [
      ["Clarifying questions", t.clarifying_questions],
      ["Risks & assumptions", t.risks],
      ["Suggested follow-ups", t.follow_ups],
    ];
    for (const [title, items] of sections) {
      if (!items || items.length === 0) continue;
      blocks.push(`${title}:\n${items.map((s) => `  • ${s}`).join("\n")}`);
    }
    return blocks.join("\n\n");
  }).join("\n\n---\n\n");

  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs text-muted-foreground flex-1">
          {ticks.length} coaching update{ticks.length === 1 ? "" : "s"} the
          Live Co-Pilot produced during this meeting, newest first. Each
          update reflected what had been said in the previous ~10 minutes
          at the time the tick fired.
        </p>
        <CopyButton text={allText} label="Copy all ticks" />
      </div>
      {newestFirst.map((t, i) => {
        const sections: Array<{
          title: string;
          items: string[] | undefined;
        }> = [
          { title: "Clarifying questions", items: t.clarifying_questions },
          { title: "Risks & assumptions", items: t.risks },
          { title: "Suggested follow-ups", items: t.follow_ups },
        ];
        const generated = t.generated_at
          ? new Date(t.generated_at).toLocaleString()
          : "";

        // Plain-text version of this single tick — for the per-card
        // Copy button. Same format as the all-ticks blob above so
        // pasted output is consistent regardless of which button was
        // used.
        const tickText = (() => {
          const blocks: string[] = [];
          if (generated) blocks.push(`=== ${generated} ===`);
          for (const { title, items } of sections) {
            if (!items || items.length === 0) continue;
            blocks.push(`${title}:\n${items.map((s) => `  • ${s}`).join("\n")}`);
          }
          return blocks.join("\n\n");
        })();

        return (
          <div
            key={(t.generated_at || "") + i}
            className="rounded-md border bg-muted/30 p-3 space-y-2"
          >
            <div className="flex items-center justify-between text-[10px] uppercase tracking-wide text-muted-foreground">
              <span>{generated}</span>
              <div className="flex items-center gap-2">
                {t.segment_count > 0 && (
                  <span>{t.segment_count} segments</span>
                )}
                <CopyButton text={tickText} label="Copy" />
              </div>
            </div>
            {sections.map(({ title, items }) => {
              if (!items || items.length === 0) return null;
              const sectionText =
                `${title}:\n${items.map((s) => `  • ${s}`).join("\n")}`;
              return (
                <div key={title} className="space-y-1">
                  <div className="flex items-center justify-between">
                    <p className="text-[10px] uppercase tracking-wide text-muted-foreground">
                      {title}
                    </p>
                    <CopyButton text={sectionText} label="Copy" />
                  </div>
                  <ul className="space-y-1">
                    {items.map((s, j) => (
                      <li
                        key={j}
                        className="text-sm leading-snug flex gap-2 group"
                      >
                        <span className="text-muted-foreground select-none">
                          •
                        </span>
                        <span className="flex-1">{s}</span>
                        <CopyButton
                          text={s}
                          label="Copy"
                          className="opacity-0 group-hover:opacity-100"
                        />
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

function TranscriptView({ session }: { session: SessionFull }) {
  if (!session.segments || session.segments.length === 0) {
    return <p className="text-sm text-muted-foreground text-center py-8">No transcript yet. Run Process.</p>;
  }
  // Build a copy-ready plain-text version with resolved speaker names
  // so the clipboard contents look the same as what's on screen.
  const plain = session.segments.map((seg) => {
    const name = session.speakers[seg.speaker_id]?.display_name || seg.speaker_id;
    return `[${formatTime(seg.start)}] ${name}: ${seg.text}`;
  }).join("\n");
  return (
    <div className="space-y-2">
      <div className="flex justify-end">
        <CopyButton text={plain} label="Copy transcript" />
      </div>
      {/* Sans for what was said — it's prose, and in a code face a
          conversation reads like a log. Only the timestamps stay mono,
          where the digits need to line up. */}
      <div className="space-y-0.5 text-[14.5px] leading-relaxed max-w-full">
        {session.segments.map((seg, i) => {
          const name = session.speakers[seg.speaker_id]?.display_name || seg.speaker_id;
          const start = formatTime(seg.start);
          return (
            <div key={i} className="flex gap-4 rounded-[8px] px-2 py-1 hover:bg-muted/50 min-w-0">
              <span className="w-12 shrink-0 pt-[3px] font-mono text-xs tabular-nums text-muted-foreground">{start}</span>
              <span className="w-36 shrink-0 truncate font-semibold text-primary">{name}</span>
              <span className="flex-1 min-w-0 break-words">{seg.text}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// MERGING ONE PERSON THE DIARIZER SPLIT IN TWO.
//
// pyannote hands out a second label for the same participant partway
// through a meeting — an echo, a headset swap, someone unmuting into a
// different audio path. Naming is per-label, so the half that matched a
// saved profile gets the name and the other half stays SPEAKER_03, and
// the transcript reads as a named person talking to a stranger who is
// the same person.
//
// The backend merges the cases that are certain on its own (two labels
// on one profile, two labels with one name). What is left is the case
// only the person who was in the meeting can settle: two labels that
// merely SOUND alike. So this view offers the suggestion and does the
// merge on request — it never decides.
function SpeakersView({
  session,
  onRenamed,
}: {
  session: SessionFull;
  onRenamed: () => void | Promise<void>;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [merging, setMerging] = useState(false);
  const [suggestions, setSuggestions] = useState<
    { into: string; absorb: string[]; reason: string; similarity: number | null; names: string[] }[]
  >([]);
  const [dismissed, setDismissed] = useState<string[]>([]);
  // Labels this view has merged away. The refetch normally removes
  // them; this is what keeps them off the screen when it does not.
  const [gone, setGone] = useState<string[]>([]);

  // DECLARED AFTER `gone`, DELIBERATELY. This filter used to sit above
  // the useState calls, which made every render of this tab throw
  // "Cannot access 'gone' before initialization" and took the whole
  // window down with it (field repro 2026-09-11). TypeScript does not
  // flag it: the reference is inside a closure, and a closure COULD be
  // called later — it is `.filter` calling it immediately that turns a
  // legal-looking hoist into a crash.
  // Unattributed lines (no voice matched) are listed last: they are not
  // a person, and the count on the tab leaves them out.
  const speakers = Object.values(session.speakers)
    .filter((sp) => !gone.includes(sp.speaker_id))
    .sort((a, b) => Number(isUnattributed(a.speaker_id)) - Number(isUnattributed(b.speaker_id)));

  const sessionId = session.session_id;
  const speakerCount = speakers.length;

  useEffect(() => {
    // Nothing to suggest below two speakers, and asking would light up
    // the backend's ECAPA path for no reason. Returning without
    // clearing keeps this effect free of a synchronous setState; the
    // render below ignores stale suggestions on its own.
    if (speakerCount < 2) return;
    let live = true;
    api
      .speakerMergeSuggestions(sessionId)
      .then((r) => { if (live) setSuggestions(r.suggestions); })
      // A suggestion that cannot be fetched is not an error worth a
      // toast — the merge button still works, and this panel is the
      // convenience, not the feature.
      .catch(() => { if (live) setSuggestions([]); });
    return () => { live = false; };
  }, [sessionId, speakerCount]);

  const toggle = (speakerId: string) =>
    setSelected((prev) =>
      prev.includes(speakerId)
        ? prev.filter((s) => s !== speakerId)
        : [...prev, speakerId]);

  // THE MERGE AND THE REFRESH ARE TWO OUTCOMES, NOT ONE.
  //
  // Field repro 2026-09-10: the merge returned 200 and rewrote 153
  // segments, the refresh that followed it returned 500 (a session
  // copy on a Drive mount was momentarily locked by the sync client),
  // and this function reported "Could not merge those speakers" — of
  // the two things that happened, it announced the one that had not.
  // The list then stayed stale, so the next click landed on a speaker
  // the merge had already removed and produced "Speaker not on this
  // session", three steps from the actual fault.
  //
  // So: the merge's own result is reported on its own, the absorbed
  // labels are dropped from this view immediately rather than waiting
  // for a refetch that may not arrive, and a refresh failure is
  // reported as what it is.
  const runMerge = async (ids: string[]) => {
    setMerging(true);
    let merged: Awaited<ReturnType<typeof api.mergeSpeakers>> | null = null;
    try {
      merged = await api.mergeSpeakers(sessionId, ids);
    } catch (e) {
      toast.error("Could not merge those speakers", {
        description: e instanceof Error ? e.message : String(e),
      });
      setMerging(false);
      return;
    }

    const moved = merged.merge.segments_moved;
    const name = merged.merge.display_name;
    toast.success(`Merged into ${name}`, {
      description: `${moved} segment${moved === 1 ? "" : "s"} now read as ${name}.`,
    });
    // Local truth, applied before any refetch: these labels are gone,
    // and a row for one of them is a button that can only fail.
    setGone((g) => [...g, ...merged!.merge.absorbed]);
    setSelected([]);
    setSuggestions([]);

    try {
      await onRenamed();
    } catch (e) {
      toast.warning("Merged, but the view could not be refreshed", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setMerging(false);
    }
  };

  if (speakers.length === 0) {
    return <p className="text-sm text-muted-foreground text-center py-8">No speakers identified yet.</p>;
  }

  // A suggestion names two labels. After a merge one of them is gone,
  // so anything left over from the previous fetch would point at a
  // speaker that no longer exists — drop it here rather than render it.
  const present = new Set(speakers.map((sp) => sp.speaker_id));
  const open = suggestions.filter(
    (s) => [s.into, ...s.absorb].every((id) => present.has(id))
      && !dismissed.includes([s.into, ...s.absorb].sort().join("+")));

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground mb-3">
        Click a speaker&apos;s name to rename them. The new name flows into the transcript,
        summary, action items, and decisions (next time you regenerate them).
        Tick two or more to merge them into one person.
      </p>

      {open.map((sug) => {
        const key = [sug.into, ...sug.absorb].sort().join("+");
        const pct = sug.similarity == null ? null : Math.round(sug.similarity * 100);
        return (
          <div
            key={key}
            className="rounded-lg border border-primary/40 bg-primary/5 p-3 space-y-2"
          >
            <div className="text-sm">
              <span className="font-medium">
                {sug.names.length > 2
                  ? `${sug.names.slice(0, -1).join(", ")} and ${sug.names[sug.names.length - 1]}`
                  : sug.names.join(" and ")}
              </span>{" "}
              {/* The wording has to match the evidence. "Sound like the
                  same person" over a NAME match is wrong twice: it is
                  not what was measured, and it invites the user to
                  second-guess a decision the app already made. */}
              {sug.reason === "same name"
                ? "are both named that — the diarizer split one person in two"
                : sug.reason === "same known-speaker profile"
                ? "are both linked to the same known speaker"
                : "sound like the same person"}
              {pct != null && (
                <span className="text-muted-foreground"> · {pct}% voice match</span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                className="h-7 px-3"
                disabled={merging}
                onClick={() => runMerge([sug.into, ...sug.absorb])}
              >
                {merging
                  ? <Loader2 className="h-3 w-3 animate-spin mr-1" />
                  : <Users className="h-3 w-3 mr-1" />}
                {sug.names.length > 2 ? `Merge all ${sug.names.length}` : "Merge them"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="h-7 px-3"
                disabled={merging}
                onClick={() => setDismissed((d) => [...d, key])}
              >
                <X className="h-3 w-3 mr-1" />
                Different people
              </Button>
            </div>
          </div>
        );
      })}

      {selected.length > 0 && (
        <div className="flex items-center gap-2 rounded-lg border bg-muted/40 p-3">
          <span className="text-sm flex-1 min-w-0">
            {selected.length} selected
            {selected.length < 2 && (
              <span className="text-muted-foreground"> · pick one more to merge</span>
            )}
          </span>
          <Button
            size="sm"
            className="h-7 px-3"
            disabled={merging || selected.length < 2}
            onClick={() => runMerge(selected)}
          >
            {merging
              ? <Loader2 className="h-3 w-3 animate-spin mr-1" />
              : <Users className="h-3 w-3 mr-1" />}
            Merge into one person
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-3"
            disabled={merging}
            onClick={() => setSelected([])}
          >
            Clear
          </Button>
        </div>
      )}

      {speakers.map((sp) => {
        const count = session.segments.filter((s) => s.speaker_id === sp.speaker_id).length;
        return (
          <SpeakerRow
            key={sp.speaker_id}
            sessionId={session.session_id}
            speaker={sp}
            segmentCount={count}
            onRenamed={onRenamed}
            selected={selected.includes(sp.speaker_id)}
            onToggleSelected={() => toggle(sp.speaker_id)}
            disabled={merging}
          />
        );
      })}
    </div>
  );
}

function SpeakerRow({
  sessionId, speaker, segmentCount, onRenamed,
  selected = false, onToggleSelected, disabled = false,
}: {
  sessionId: string;
  speaker: Speaker;
  segmentCount: number;
  onRenamed: () => void | Promise<void>;
  selected?: boolean;
  onToggleSelected?: () => void;
  disabled?: boolean;
}) {
  const speakerId = speaker.speaker_id;
  const displayName = speaker.display_name;
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(displayName);
  const [saving, setSaving] = useState(false);

  useEffect(() => { setValue(displayName); }, [displayName]);

  // An auto-match is "pending review" when the backend linked the
  // speaker to a profile but the user hasn't confirmed or rejected yet.
  // The match_confidence number doubles as the badge text.
  const pendingMatch =
    !!speaker.profile_id
    && speaker.match_confidence != null
    && speaker.match_confirmed === false;
  const confidencePct = pendingMatch && speaker.match_confidence != null
    ? Math.round(speaker.match_confidence * 100)
    : null;

  const save = async () => {
    const next = value.trim();
    if (!next || next === displayName) {
      setEditing(false);
      setValue(displayName);
      return;
    }
    setSaving(true);
    try {
      const res = await api.renameSpeaker(sessionId, speakerId, next);
      // Honest toast: tell the user what actually happened with the
      // cross-session profile, not just that the display name changed.
      // Same-named speakers get linked silently — no need to brag — but
      // skipped fingerprinting needs a heads-up so the user doesn't
      // wonder why Settings → Known Speakers stays empty.
      switch (res.profile_action) {
        case "created":
          toast.success(`Saved voice profile for "${next}". Future meetings will auto-tag them.`);
          break;
        case "linked":
          toast.success(`Linked to existing "${next}" profile.`);
          break;
        case "refined":
          toast.success(`Refined "${next}" voice profile.`);
          break;
        case "skipped":
          toast.warning(
            `Renamed to "${next}", but no voice profile saved.`,
            { description: res.profile_skip_reason ?? undefined },
          );
          break;
      }
      setEditing(false);
      await onRenamed();
    } catch (e) {
      toast.error(`Rename failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  const cancel = () => {
    setEditing(false);
    setValue(displayName);
  };

  const confirmMatch = async () => {
    if (!speaker.profile_id) return;
    setSaving(true);
    try {
      await api.confirmSpeakerMatch(sessionId, speakerId, speaker.profile_id);
      toast.success(`Confirmed: this is ${displayName}`);
      await onRenamed();
    } catch (e) {
      toast.error(`Confirm failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  const rejectMatch = async () => {
    setSaving(true);
    try {
      await api.rejectSpeakerMatch(sessionId, speakerId);
      toast.info(`Reset to ${speakerId}. You can rename them manually now.`);
      await onRenamed();
    } catch (e) {
      toast.error(`Reject failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex items-center gap-4 rounded-lg border p-3">
      {/* Selecting is how two labels get merged back into one person.
          The avatar doubles as the control so the row does not grow a
          column that is empty in the single-speaker case. */}
      <button
        type="button"
        role="checkbox"
        aria-checked={selected}
        aria-label={`Select ${displayName || speakerId} for merging`}
        onClick={onToggleSelected}
        disabled={disabled || !onToggleSelected}
        className={`flex h-10 w-10 items-center justify-center rounded-full shrink-0 transition-colors ${
          selected
            ? "bg-primary text-primary-foreground"
            : "bg-accent text-accent-foreground hover:bg-accent/70"
        } disabled:opacity-50`}
      >
        {selected ? <Check className="h-4 w-4" /> : <Users className="h-4 w-4" />}
      </button>
      <div className="flex-1 min-w-0">
        {editing ? (
          <div className="flex items-center gap-2">
            <Input
              autoFocus
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") save();
                if (e.key === "Escape") cancel();
              }}
              disabled={saving}
              className="h-8"
            />
            <Button size="sm" onClick={save} disabled={saving} className="h-8">
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
            </Button>
            <Button size="sm" variant="ghost" onClick={cancel} disabled={saving} className="h-8">
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
        ) : (
          <div className="flex items-center gap-2 flex-wrap">
            <button
              onClick={() => setEditing(true)}
              className="group flex items-center gap-2 text-left min-w-0"
            >
              <span className="text-sm font-medium truncate">{displayName || speakerId}</span>
              <Pencil className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 shrink-0" />
            </button>
            {pendingMatch && confidencePct != null && (
              <span
                className="rounded-full border border-primary/40 bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary"
                title="The backend matched this voice to a saved profile. Confirm or reject below."
              >
                Likely match · {confidencePct}%
              </span>
            )}
          </div>
        )}
        <div className="text-xs text-muted-foreground">
          {speakerId} · {segmentCount} segments
          {speaker.match_confirmed && speaker.profile_id && (
            <span className="ml-2 text-primary/80">· profile linked</span>
          )}
        </div>
        {pendingMatch && !editing && (
          <div className="mt-2 flex items-center gap-2">
            <Button
              size="sm"
              onClick={confirmMatch}
              disabled={saving}
              className="h-7 px-3"
            >
              {saving ? <Loader2 className="h-3 w-3 animate-spin mr-1" /> : <Check className="h-3 w-3 mr-1" />}
              Yes, this is {displayName}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={rejectMatch}
              disabled={saving}
              className="h-7 px-3"
            >
              <X className="h-3 w-3 mr-1" />
              Not them
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

function MarkdownBlock({ content }: { content: string }) {
  if (!content) {
    return <p className="text-sm text-muted-foreground text-center py-8">Nothing here yet.</p>;
  }
  return (
    <div className="relative">
      <CopyButton text={content} className="absolute right-2 top-2 z-10" />
      <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-relaxed bg-muted/40 rounded-lg p-5 pr-12 max-w-full overflow-x-hidden">
        {content}
      </pre>
    </div>
  );
}

// Shared one-click clipboard copy. Lives next to the content it copies
// so the user doesn't have to select-all / right-click / paste — the
// pattern that motivated this in the first place. Falls back to a
// textarea + execCommand path when navigator.clipboard isn't available
// (older WebViews, non-secure contexts).
function CopyButton({
  text, label = "Copy", className = "",
}: { text: string; label?: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  const onClick = async () => {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setCopied(true);
      toast.success("Copied to clipboard");
      setTimeout(() => setCopied(false), 1500);
    } catch (e) {
      toast.error(`Copy failed: ${e instanceof Error ? e.message : e}`);
    }
  };
  return (
    <Button
      variant="ghost"
      size="sm"
      className={`h-7 text-xs ${className}`}
      onClick={onClick}
      title="Copy to clipboard"
    >
      {copied ? <Check className="h-3.5 w-3.5 mr-1" /> : <Copy className="h-3.5 w-3.5 mr-1" />}
      {copied ? "Copied" : label}
    </Button>
  );
}

function formatTime(s: number): string {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}


/** What happened when an imported transcript's named speakers were
 *  learned as known voices (server._learn_voices_from_transcript). */
function VoiceLearningNote({ session }: { session: SessionFull }) {
  const v = session.voice_learning;
  if (!v) return null;
  if (v.state === "learned" && v.learned.length) {
    const names = v.learned.map((x) => x.name);
    const list = names.length > 1
      ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`
      : names[0];
    return (
      <div className="mb-3 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200">
        Learned {names.length === 1 ? "a voice" : `${names.length} voices`} from
        this meeting&apos;s transcript: {list}. They&apos;ll be named
        automatically in future calls, live and after processing.
      </div>
    );
  }
  return (
    <div className="mb-3 rounded-md border px-3 py-2 text-xs text-muted-foreground">
      Voices weren&apos;t saved from this transcript
      {v.reason ? ` — ${v.reason}` : ""}. Speakers can still be named here
      one at a time.
    </div>
  );
}


/** m:ss, or h:mm:ss past the hour. */
function formatClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}


/** "What I missed": the catch-up brief for a meeting you weren't in.
 *  Made automatically for imported meetings; one click for any other. */
// The last recap made with the Recap button during the call: what the
// people on it read out and agreed on. Shown as it was, labelled with how
// far into the call it went — the summary above is made from the full
// recording and may say more.
function CallRecapCard({ recap }: { recap: SessionFull["live_recap"] }) {
  if (!recap || !("recap" in recap) || !recap.recap) return null;
  return (
    <section className="rounded-lg border bg-muted/30 p-4">
      <div className="mb-2 flex items-center gap-2">
        <h3 className="text-sm font-semibold">Recap during the call</h3>
        <span className="text-xs text-muted-foreground">
          as of {callClock(recap.as_of_s)}
        </span>
        <CopyButton text={recap.recap} className="ml-auto" />
      </div>
      <RecapBody markdown={recap.recap} />
    </section>
  );
}

function CatchUpCard({ session, onMade }: {
  session: SessionFull;
  onMade: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const brief = session.catch_up;
  const hasTranscript = (session.segments?.length ?? 0) > 0;

  const make = async () => {
    setBusy(true);
    try {
      await api.makeCatchUp(session.session_id);
      await onMade();
    } catch (e) {
      toast.error(`Couldn't write the brief: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };

  if (!brief) {
    if (!hasTranscript || session.processing_now) return null;
    return (
      <div className="flex items-center justify-between gap-3 rounded-lg border border-dashed px-3 py-2.5">
        <p className="text-xs text-muted-foreground">
          Weren&apos;t in this meeting? Get a short brief: what was decided,
          what&apos;s asked of you, what&apos;s still open, and what changed
          since the last meeting with this client.
        </p>
        <Button size="sm" variant="outline" onClick={make} disabled={busy}>
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin mr-2" /> : null}
          Catch me up
        </Button>
      </div>
    );
  }

  const prev = brief.compared_with;
  const sections: [string, string[]][] = [
    ["Decided", brief.decisions],
    ["Asked of you or your team", brief.asks_of_you],
    ["Still open", brief.open_questions],
    [prev
      ? `Changed since ${prev.display_name || "last time"} (${(prev.started_at || "").slice(0, 10)})`
      : "", brief.changes_since_last],
  ];
  return (
    <div className="space-y-3 rounded-[14px] border border-ai/25 bg-ai-soft p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-xs font-semibold uppercase tracking-wider text-ai-foreground">What I missed</div>
          {brief.headline && <p className="mt-1 text-sm font-medium">{brief.headline}</p>}
        </div>
        <Button size="sm" variant="ghost" onClick={make} disabled={busy}
          title="Write the brief again from the current transcript">
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : "Redo"}
        </Button>
      </div>
      {sections.map(([label, items]) => label && items.length > 0 && (
        <div key={label}>
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">{label}</div>
          <ul className="ml-4 list-disc text-sm">
            {items.map((x, k) => <li key={k}>{x}</li>)}
          </ul>
        </div>
      ))}
      {brief.worth_hearing.length > 0 && (
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Worth hearing yourself</div>
          <ul className="ml-4 list-disc text-sm">
            {brief.worth_hearing.map((m, k) => (
              <li key={k}><span className="tabular-nums text-muted-foreground">{m.at}</span> — {m.why}</li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-[11px] text-muted-foreground">
        Written by AI from the transcript. Also exported as
        what_i_missed with the meeting&apos;s other files.
      </p>
    </div>
  );
}

