"use client";

import {
  useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore,
} from "react";
import AppLayoutToolbar from "@cloudscape-design/components/app-layout-toolbar";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import { I18nProvider } from "@cloudscape-design/components/i18n";
import messages from "@cloudscape-design/components/i18n/messages/all.en";
import { api, openExternal, type Meeting, type SessionSummary } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { nativeNotify } from "@/lib/native-notify";
import { navView, resolveNav } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { refreshRecordingStatus, useRecordingStatus } from "@/lib/recording-status";
import { loadTheme, saveTheme, subscribeTheme } from "@/lib/theme";
import { useRecordingNotices } from "@/lib/use-recording-notices";
import {
  ActivityPanel, ActivityStatus, useActivity,
} from "@/components/shell/activity";
import { Notices } from "@/components/shell/notices";
import { SideNav, type StorageUse } from "@/components/shell/side-nav";
import { useSidePanelFrame } from "@/components/shell/side-panel";
import { StartScreen } from "@/components/shell/start-screen";
import { TopBar } from "@/components/shell/top-bar";
import { InsightsView } from "@/components/insights-view";
import { TodayView } from "@/components/today-view";
import { OnboardingTour } from "@/components/onboarding-tour";
import { tourSeen } from "@/lib/tour";
import { RecordView } from "@/components/record-view";
import { SettingsView } from "@/components/settings-view";
import { SessionsView } from "@/components/sessions-view";
import { FollowUpsView } from "@/components/follow-ups-view";
import { DecisionsView } from "@/components/decisions-view";
import { KnowledgeView } from "@/components/knowledge-view";
import { ClientsView } from "@/components/clients-view";
import { EngagementView } from "@/components/engagement-view";
import { PrepBriefView } from "@/components/prep-brief-view";
import { CommitmentsView } from "@/components/commitments-view";
import { UsageGuideView } from "@/components/usage-guide-view";
import { CalendarMonitor } from "@/components/calendar-monitor";
import { MeetingPanel, type MeetingRequest } from "@/components/meeting/meeting-panel";
import { useUnprocessedSessions } from "@/lib/useUnprocessedSessions";
import { ViewErrorBoundary } from "@/components/view-error-boundary";

// Whether the menu shows icons only. The key predates Cloudscape.
const NAV_COLLAPSED_KEY = "navCollapsed";

/** Views that draw their own page title, as their screen needs it. */
const OWN_HEADER = new Set<string>([
  "clients", "commitments", "decisions", "engagements", "follow-ups", "help", "insights", "knowledge-base",
  "prep-brief", "record", "sessions", "today",
]);

export default function Home() {
  const [backendReady, setBackendReady] = useState(false);
  // setNav takes any id, retired ones included; `nav` is what it means.
  const [navRaw, setNav] = useState<string>("record");
  const nav = resolveNav(navRaw);
  // The page scrolls as one, so a new view would open where the last one
  // was scrolled to (field report 2026-08-11). Not smooth: it should
  // already be at the top when it paints.
  useEffect(() => { window.scrollTo(0, 0); }, [nav]);

  const [navCollapsed, setNavCollapsed] = useState(false);
  useEffect(() => {
    // Read after mount: the app is a static export, so its first render
    // happens at build time, where there is no localStorage.
    // Deferred to a microtask so this reads as "subscribe to an external
    // system after mount" rather than a synchronous cascading setState
    // in the effect body (react-hooks/set-state-in-effect).
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      try {
        setNavCollapsed(localStorage.getItem(NAV_COLLAPSED_KEY) === "1");
      } catch {
        /* storage unavailable (private mode / blocked) — stay expanded */
      }
    });
    return () => { cancelled = true; };
  }, []);
  const onNavOpen = useCallback((open: boolean) => {
    setNavCollapsed(!open);
    try { localStorage.setItem(NAV_COLLAPSED_KEY, open ? "0" : "1"); }
    catch { /* storage unavailable: it still applies until the app closes */ }
  }, []);
  // Opt-in "Today" daily-briefing tab. Hidden + skipped as landing view
  // unless the user enables it in Settings. Persisted server-side.
  const [todayEnabled, setTodayEnabled] = useState(false);
  const mode = useSyncExternalStore(
    subscribeTheme, () => loadTheme().mode, () => "light" as const);
  // Auto-land on Today only ONCE per app launch (when enabled) — so the
  // periodic settings refresh on window focus doesn't yank the user back
  // to Today after they've navigated elsewhere.
  const didInitialLandRef = useRef(false);
  // First-run guided tour. Opens automatically on a true first run (no
  // usable AI key AND no sessions) unless previously dismissed; also
  // re-openable from the Help tab.
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const onboardingCheckedRef = useRef(false);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  // Configured clients (from client_configs.json). Merged into
  // existingClients so the Sessions detail dialog's client picker also
  // surfaces clients that were created but haven't been tagged on a
  // session yet. Refreshed alongside sessions.
  const [clientConfigs, setClientConfigs] = useState<Record<string, { export_folder: string; display_name?: string }>>({});
  const [storage, setStorage] = useState<StorageUse | null>(null);
  const [notifyMinutes, setNotifyMinutes] = useState(0);
  // The meeting whose details are open beside the page.
  const [details, setDetails] = useState<MeetingRequest | null>(null);
  const unsaved = useRef(false);
  const noteUnsaved = useCallback((is: boolean) => { unsaved.current = is; }, []);

  // Calendar state lives here (not in RecordView) so switching nav and
  // coming back doesn't drop the already-loaded meetings. RecordView
  // unmounts on nav change and would come back with an empty list until
  // the next fetch.
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [meetingsLoading, setMeetingsLoading] = useState(false);

  const [settingsTab, setSettingsTab] = useState<string | undefined>(undefined);
  /** Whether the open meeting may go: what was typed there goes too. */
  const mayLeave = async () => !unsaved.current || confirmDialog(
    "This meeting has changes that are not saved. Leave without saving them?",
    { title: "Changes not saved" });
  const openSession: OpenMeeting = async (id, tab = "overview") => {
    if (id === details?.id || await mayLeave()) setDetails({ id, tab });
  };
  const closeDetails = async () => { if (await mayLeave()) setDetails(null); };
  /** Go to another view. A meeting's details stay behind. Settings opens
   *  on its first tab, or on the one that a link names. */
  const navigate = async (id: string, tab?: string) => {
    if (id !== nav && details) {
      if (!(await mayLeave())) return;
      setDetails(null);
    }
    setSettingsTab(tab);
    setNav(id);
  };

  const existingClients = (() => {
    const seen = new Map<string, string>();
    for (const s of sessions) {
      const name = (s.client || "").trim();
      if (!name) continue;
      const key = name.toLowerCase();
      if (!seen.has(key)) seen.set(key, name);
    }
    for (const cfg of Object.values(clientConfigs)) {
      const name = (cfg.display_name || "").trim();
      if (!name) continue;
      const key = name.toLowerCase();
      if (!seen.has(key)) seen.set(key, name);
    }
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  })();
  // Scope projects to the client they were tagged under so the detail
  // dialog's Project dropdown doesn't offer a project from a different
  // customer (which would silently mis-tag the session on save).
  const projectsByClient: Record<string, string[]> = {};
  for (const s of sessions) {
    const c = (s.client || "").trim().toLowerCase();
    const p = (s.project || "").trim();
    if (!c || !p) continue;
    if (!projectsByClient[c]) projectsByClient[c] = [];
    if (!projectsByClient[c].includes(p)) projectsByClient[c].push(p);
  }
  for (const k of Object.keys(projectsByClient)) projectsByClient[k].sort();

  const [backendAttempts, setBackendAttempts] = useState(0);
  const [backendFailed, setBackendFailed] = useState(false);
  const [appVersion, setAppVersion] = useState<string>("");
  // THE single shared recording poll (src/lib/recording-status.ts).
  // The sidebar badge below and the Record view read this exact same
  // object — field report 2026-08-11 was the two of them holding
  // separate copies and drifting apart after a failed Stop.
  const { status: recordingStatus, reachable, consecutiveFailures } =
    useRecordingStatus();
  // Derived, not stored. There is no local "am I recording" state to
  // fall out of date: the badge renders whatever the last successful
  // poll said, full stop.
  const [stopping, setStopping] = useState(false);
  const recordingNow = useMemo(() => ({
    isRecording: !!recordingStatus?.is_recording,
    sessionId: recordingStatus?.session_id ?? null,
    startedAt: recordingStatus?.started_at ?? null,
    autoSubject: recordingStatus?.auto_record_subject ?? null,
    captureWarning: recordingStatus?.capture_warning ?? null,
    captureWarningCode: recordingStatus?.capture_warning_code ?? null,
  }), [recordingStatus]);
  // Sidebar pipeline message: shown WITHOUT a spinner once nothing is
  // actually in flight, and cleared a few seconds after the backend
  // goes idle so the sidebar returns to a clean state instead of
  // parking a stale sentence forever. `current_status` on the backend
  // is a write-once mailbox that's never cleared (see api.ts), so this
  // is the thing that makes "Processing complete." eventually go away
  // — the backend's `is_processing` flag is what stops the SPINNER
  // immediately (that's the actual bug fix; this is polish on top of
  // it).
  //
  // Implementation note: state is only ever set from inside a
  // setTimeout callback (never synchronously in the effect body) —
  // scheduling, not deciding, happens in the effect. `hiddenStatusText`
  // just remembers "this exact string has already been shown its full
  // 8s and should fade"; the visible text is derived in `pipelineStatus`
  // below by comparing the live current_status against it.
  //
  // Guarded against clearing a message that belongs to newly-started
  // work two ways: (1) while `is_processing` is true, pipelineStatus
  // below reads current_status directly and never consults
  // `hiddenStatusText` at all, so an in-progress message can never be
  // faded out from under itself; (2) the instant work starts, any
  // pending fade timer is cancelled and the memory of what was hidden
  // is cleared, so a later message can't be mistaken for an
  // already-faded one just because the text happens to repeat.
  const [hiddenStatusText, setHiddenStatusText] = useState("");
  const fadeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    const text = recordingStatus?.current_status || "";
    const busy = !!recordingStatus?.is_processing;
    if (fadeTimerRef.current) {
      clearTimeout(fadeTimerRef.current);
      fadeTimerRef.current = null;
    }
    if (busy || !text) {
      // Busy: nothing to fade yet — pipelineStatus shows the live text
      // unconditionally while is_processing is true. Empty: nothing to
      // show at all. Either way, forget any stale "hidden" memory so a
      // later message isn't mistaken for one already faded.
      fadeTimerRef.current = setTimeout(() => setHiddenStatusText(""), 0);
      return;
    }
    fadeTimerRef.current = setTimeout(() => setHiddenStatusText(text), 8000);
  }, [recordingStatus?.current_status, recordingStatus?.is_processing]);
  useEffect(() => () => {
    if (fadeTimerRef.current) clearTimeout(fadeTimerRef.current);
  }, []);

  // Sidebar pipeline line: model warmup on cold start, transcription
  // progress during processing, or the reconnect notice while a
  // respawned backend boots. 2+ consecutive failures before we say
  // anything, so a single dropped request during a normal respawn
  // doesn't flash a scary banner.
  //
  // `loading` (spin the dial) is driven by GENUINE activity only:
  // backend unreachable, models loading, or the backend's real
  // `is_processing` in-flight signal. A `current_status` string with no
  // in-flight work behind it still shows as text (until it fades, via
  // hiddenStatusText above) but WITHOUT the spinner — that's the fix
  // for the spinner that used to run forever after "Processing
  // complete." landed.
  const pipelineStatus = useMemo<{ loading: boolean; text: string }>(() => {
    if (!reachable && consecutiveFailures >= 2) {
      return {
        loading: true,
        text: "Reconnecting to backend… (it restarted — one moment)",
      };
    }
    if (recordingStatus?.models_loading) {
      return { loading: true, text: "Loading AI models…" };
    }
    if (recordingStatus?.is_processing && recordingStatus?.current_status) {
      return { loading: true, text: recordingStatus.current_status };
    }
    const text = recordingStatus?.current_status || "";
    if (text && text !== hiddenStatusText) {
      return { loading: false, text };
    }
    return { loading: false, text: "" };
  }, [recordingStatus, reachable, consecutiveFailures, hiddenStatusText]);
  const sidePanel = useSidePanelFrame();

  const openRecord = useCallback(() => setNav("record"), []);
  useRecordingNotices(recordingStatus, openRecord);

  const activity = useActivity({
    pipeline: recordingStatus?.pipeline ?? null,
    statusText: pipelineStatus.text,
    busy: pipelineStatus.loading,
  });

  // App-wide external-link handler. In a Tauri webview a plain
  // <a target="_blank"> never reaches the system browser, so EVERY
  // external link in the app (Join meeting, Settings/API console
  // links, Usage Guide, etc.) silently did nothing in the packaged
  // build. One delegated listener routes any http(s) anchor click
  // through the real OS opener — no per-component changes needed.
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0) return;
      const a = (e.target as HTMLElement | null)?.closest?.("a");
      const href = a?.getAttribute("href") || "";
      if (/^https?:\/\//i.test(href)) {
        e.preventDefault();
        openExternal(href);
      }
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);

  // Pull the installed Tauri app version so the sidebar shows the real
  // build number instead of a stale hardcoded string.
  useEffect(() => {
    (async () => {
      try {
        const { getVersion } = await import("@tauri-apps/api/app");
        const v = await getVersion();
        setAppVersion(v);
      } catch {
        // Not running under Tauri (e.g. `next dev` in a browser) — keep blank.
      }
    })();
  }, []);

  // Quiet check-for-updates on app launch. If a newer release exists on
  // GitHub, surface a single non-blocking toast with a Download action
  // that opens the GitHub release page in the default browser. Failures
  // (no network, GitHub rate-limit, deleted repo) collapse silently —
  // we don't want to nag users about transient issues at startup. The
  // full UI lives in Settings → App Updates; this is just the "nudge."
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const { checkForUpdate, downloadUpdate } = await import("@/lib/updater");
        const result = await checkForUpdate();
        if (cancelled) return;
        if (result.kind === "available") {
          toast.message(`Update available: v${result.release.version}`, {
            description: "Click Download to grab the installer for your OS.",
            duration: 12000,
            action: {
              label: "Download",
              onClick: () => {
                downloadUpdate(result.release).catch((e: unknown) => {
                  toast.error("The update was not installed", {
                    description: e instanceof Error ? e.message : String(e),
                    duration: Infinity,
                  });
                });
              },
            },
          });
        }
      } catch {
        // Silent.
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    // Max startup wait. Cold-starts on corporate laptops where every
    // torch/pyannote DLL hits the AV scanner can take 2-3 minutes on
    // first launch. After that the OS page cache makes launches fast.
    // We'd rather keep retrying quietly than show a false "failed"
    // screen to users who just need to wait.
    const MAX_ATTEMPTS = 240; // 4 minutes
    const check = async () => {
      try {
        await api.health();
        if (!cancelled) setBackendReady(true);
      } catch {
        if (cancelled) return;
        attempts += 1;
        setBackendAttempts(attempts);
        if (attempts >= MAX_ATTEMPTS) {
          setBackendFailed(true);
        } else {
          setTimeout(check, 1000);
        }
      }
    };
    check();
    return () => { cancelled = true; };
  }, []);

  const reloadSessions = useCallback(async () => {
    try {
      const [s, stats, settings, cfgs] = await Promise.all([
        api.listSessions(),
        api.getRetentionStats().catch(() => null),
        api.getSettings().catch(() => null),
        api.getClientConfigs().catch(() => ({} as Record<string, { export_folder: string; display_name?: string }>)),
      ]);
      setSessions(s);
      setStorage(stats);
      setClientConfigs(cfgs);
      if (settings) {
        setNotifyMinutes(settings.notify_minutes_before);
        const enabled = !!settings.today_view_enabled;
        setTodayEnabled(enabled);
        // First settings resolution after launch: if Today is enabled,
        // make it the landing view. Guarded by the ref so re-fetches on
        // focus don't re-navigate the user mid-session.
        if (enabled && !didInitialLandRef.current) {
          setNav("today");
        }
        didInitialLandRef.current = true;

        // First-run detection: no usable AI key AND no recordings yet →
        // this is a fresh install. Auto-open the guided tour once (unless
        // the user already dismissed it). Checked a single time per launch.
        if (!onboardingCheckedRef.current) {
          onboardingCheckedRef.current = true;
          const noKey = !settings.is_configured;
          if (noKey && s.length === 0 && !tourSeen()) {
            setOnboardingOpen(true);
          }
        }
      }
    } catch (e) {
      console.error(e);
    }
  }, [setOnboardingOpen]);

  // Sessions carry the AI-extracted fields (summary / action_items /
  // decisions) that the Follow-ups & Decisions tabs parse. Those tabs
  // read the page-level `sessions`, so without a refresh they show
  // whatever was loaded at startup — a call that auto-processed in the
  // background wouldn't appear until a full reload. Re-pull sessions
  // when the user opens one of those tabs, and when the app window
  // regains focus (e.g. tabbing back after a call finished processing).
  useEffect(() => {
    if (!backendReady) return;
    if (
      nav === "sessions" || nav === "follow-ups"
      || nav === "decisions" || nav === "clients"
      || nav === "engagements" || nav === "insights"
      || nav === "knowledge-base" || nav === "prep-brief"
    ) {
      reloadSessions();
    }
  }, [nav, backendReady, reloadSessions]);

  useEffect(() => {
    if (!backendReady) return;
    let last = 0;
    const refresh = () => {
      // Debounce: focus + visibilitychange can both fire on one tab-back.
      const now = Date.now();
      if (now - last < 10_000) return;
      last = now;
      reloadSessions();
    };
    const onVis = () => {
      if (document.visibilityState === "visible") refresh();
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [backendReady, reloadSessions]);

  // FINALIZE-IN-PROGRESS live pickup (field repro 2026-08-14): a session
  // whose finalize subprocess is still running (echo cancellation can
  // push this to several minutes) needs the Sessions list — and any
  // session-detail dialog reading from it — to notice the moment it
  // completes, without the user having to manually refresh or tab away
  // and back. Reuses the SAME `reloadSessions` every other refresh path
  // here already calls; the only new thing is an adaptive interval
  // (same idea as src/lib/recording-status.ts's RECORDING_POLL_INTERVAL_MS
  // — poll faster only while something time-sensitive is actually
  // happening) that arms itself only while at least one loaded session
  // is finalizing, and tears itself down the moment none are.
  // Includes "queued" (2026-08 serialized finalize — at most one
  // finalize subprocess runs process-wide, see backend utils/
  // finalize_gate.py) alongside "finalizing": a session waiting behind
  // another finalize job needs this same live-pickup polling just as
  // much as one actually running, so it doesn't sit un-refreshed for
  // however long the job ahead of it takes.
  const anyFinalizing = sessions.some(
    (s) => s.finalize_status === "finalizing" || s.finalize_status === "queued");
  useEffect(() => {
    if (!backendReady || !anyFinalizing) return;
    const id = setInterval(reloadSessions, 8_000);
    return () => clearInterval(id);
  }, [backendReady, anyFinalizing, reloadSessions]);

  // Calendar loader. Kept here so the list survives nav switches. On
  // errors or empty responses from a transient COM hiccup, we preserve
  // whatever meetings we already have rather than blanking the UI —
  // that was the root of the "flash away, need to refresh" behavior.
  const reloadCalendar = useCallback(async (opts?: {
    force?: boolean;
    announce?: boolean;
    // `silent=true` for background refreshes (focus-triggered): keep the
    // existing list on empty/failure so an Outlook hiccup doesn't make
    // the panel flash blank while the user is just tabbing around.
    silent?: boolean;
  }) => {
    const force = !!opts?.force;
    const announce = !!opts?.announce;
    const silent = !!opts?.silent;
    setMeetingsLoading(true);
    try {
      const cal = await api.getUpcomingMeetings(168, force);
      setMeetings((prev) => {
        // Backend returned nothing but we already had meetings — keep
        // the prior list. Specifically guards the Outlook-COM-timeout
        // path that returns [] after 15s. For silent refreshes we always
        // preserve; for explicit Refresh clicks we only preserve when
        // the request wasn't forced (i.e. cache-hit empty).
        if (cal.length === 0 && prev.length > 0 && (silent || !force)) {
          return prev;
        }
        return cal;
      });
      if (announce) toast.success(`Loaded ${cal.length} upcoming meetings`);
    } catch (e) {
      if (announce) {
        toast.error(`Calendar: ${e instanceof Error ? e.message : e}`);
      }
      // don't clobber an existing list on transient failure
    } finally {
      setMeetingsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (backendReady) {
      reloadSessions();
      reloadCalendar();
    }
  }, [backendReady, reloadCalendar]);

  // If Today gets disabled (in Settings) while the user is sitting on it,
  // bounce them to Record so they're not stranded on a now-hidden tab.
  useEffect(() => {
    if (!todayEnabled && nav === "today") setNav("record");
  }, [todayEnabled, nav]);

  // Auto pre-meeting brief notifications. The backend loop generates
  // briefs before meetings and flags un-notified ones; we poll, fire a
  // native "prep brief ready" toast, and mark them notified so each
  // fires once. Fully backend-driven generation — this only surfaces it.
  useEffect(() => {
    if (!backendReady) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const pending = await api.getPendingAutoPrepBriefs();
        if (cancelled || !pending.length) return;
        for (const b of pending) {
          void nativeNotify("Prep brief ready",
            `${b.subject} starts in about ${b.minutes_before ?? "a few"} min. The brief is ready in the app.`);
          toast.info(`Prep brief ready: ${b.subject}`, {
            description: "Generated from your prior sessions with this client.",
          });
          await api.markAutoPrepBriefNotified(b.key).catch(() => {});
        }
      } catch {
        /* transient — try again next tick */
      }
    };
    poll();
    const id = setInterval(poll, 60_000);
    return () => { cancelled = true; clearInterval(id); };
  }, [backendReady]);

  // Notification system — polls /sessions/unprocessed every 60s and fires
  // a Windows toast the first time a new unprocessed session appears. The
  // count populates the sidebar badge on the Sessions nav item.
  const { count: unprocessedCount } = useUnprocessedSessions(backendReady);

  const stopRecording = async () => {
    setStopping(true);
    try {
      await api.stopRecording();
      // The backend starts on it by itself, whichever way it was stopped.
      const settings = await api.getSettings().catch(() => null);
      toast.success("Recording stopped", {
        description: settings?.auto_process_after_stop
          ? "It is transcribed and summarized in the background. That can take several minutes."
          : undefined,
      });
    } catch (err) {
      // The indicator stays. The backend may still be recording, and only
      // its own answer may clear it: guessing is how two parts of the app
      // came to disagree (field report 2026-08-11).
      toast.error(`Couldn't stop: ${err instanceof Error ? err.message : err}`, {
        description:
          "The backend didn't answer. If it restarted, the recording "
          + "indicator clears itself as soon as it can be reached again.",
      });
    } finally {
      setStopping(false);
    }
    // Ask now instead of at the next poll.
    refreshRecordingStatus();
  };

  if (!backendReady) {
    return (
      <I18nProvider locale="en" messages={[messages]}>
        <Notices />
        <StartScreen seconds={backendAttempts} failed={backendFailed} />
      </I18nProvider>
    );
  }

  const current = navView(nav);
  const content = (
    <>
      {nav === "today" && todayEnabled && (
        <ViewErrorBoundary viewName="Today">
          <TodayView onNavigate={setNav} />
        </ViewErrorBoundary>
      )}
      {nav === "record" && (
        <ViewErrorBoundary viewName="Record">
          <RecordView
            sessions={sessions}
            clients={existingClients}
            projectsByClient={projectsByClient}
            meetings={meetings}
            meetingsLoading={meetingsLoading}
            stopping={stopping}
            onStop={stopRecording}
            onSessionsChanged={reloadSessions}
            onOpenSession={openSession}
            onRefreshCalendar={(silent) => reloadCalendar({
              force: true,
              announce: !silent,
              silent: !!silent,
            })}
          />
        </ViewErrorBoundary>
      )}
      {nav === "sessions" && (
        <ViewErrorBoundary viewName="Sessions">
          <SessionsView
            sessions={sessions}
            clients={existingClients}
            projectsByClient={projectsByClient}
            openId={details?.id ?? null}
            onReload={reloadSessions}
            onOpenSession={openSession}
            onDeleted={(id) => { if (details?.id === id) setDetails(null); }}
          />
        </ViewErrorBoundary>
      )}
      {nav === "follow-ups" && (
        <ViewErrorBoundary viewName="Follow-Ups">
          <FollowUpsView sessions={sessions} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "commitments" && (
        <ViewErrorBoundary viewName="Commitments">
          <CommitmentsView onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "decisions" && (
        <ViewErrorBoundary viewName="Decisions">
          <DecisionsView sessions={sessions} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "knowledge-base" && (
        <ViewErrorBoundary viewName="Knowledge Base">
          <KnowledgeView sessions={sessions} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "clients" && (
        <ViewErrorBoundary viewName="Clients">
          <ClientsView sessions={sessions} onReload={reloadSessions} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "engagements" && (
        <ViewErrorBoundary viewName="Engagements">
          <EngagementView sessions={sessions} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "insights" && (
        <ViewErrorBoundary viewName="Insights">
          <InsightsView sessions={sessions} clients={existingClients} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "prep-brief" && (
        <ViewErrorBoundary viewName="Prep Brief">
          <PrepBriefView sessions={sessions} meetings={meetings} onOpenSession={openSession} />
        </ViewErrorBoundary>
      )}
      {nav === "settings" && (
        <ViewErrorBoundary viewName="Settings">
          <SettingsView
            startTab={settingsTab}
            onSaved={reloadSessions}
            sessions={sessions}
            clients={existingClients}
            onOpenSession={openSession}
          />
        </ViewErrorBoundary>
      )}
      {nav === "help" && (
        <ViewErrorBoundary viewName="Usage Guide">
          <UsageGuideView
            onLaunchSetup={() => setOnboardingOpen(true)}
            onPage={(id, tab) => void navigate(id, tab)}
          />
        </ViewErrorBoundary>
      )}
    </>
  );

  return (
    <I18nProvider locale="en" messages={[messages]}>
      <Notices />
      <CalendarMonitor
        enabled={notifyMinutes > 0}
        minutesBefore={notifyMinutes}
        onStart={openRecord}
      />
      <TopBar
        recording={recordingNow.isRecording ? recordingNow : null}
        stopping={stopping}
        mode={mode}
        onStop={stopRecording}
        onNavigate={(id) => void navigate(id)}
        onMode={(m) => saveTheme({ mode: m })}
      />
      <AppLayoutToolbar
        headerSelector="#top-bar"
        toolsHide
        {...sidePanel.layout}
        navigationOpen={!navCollapsed}
        onNavigationChange={({ detail }) => onNavOpen(detail.open)}
        navigationCloseBehavior="collapse"
        navigation={(
          <SideNav
            active={nav}
            collapsed={navCollapsed}
            todayEnabled={todayEnabled}
            unprocessed={unprocessedCount}
            status={activity.headline || activity.error
              ? <ActivityStatus activity={activity} compact={navCollapsed} /> : null}
            storage={storage}
            version={appVersion}
            onNavigate={(id) => void navigate(id)}
          />
        )}
        drawers={[{
          id: "activity",
          trigger: { iconName: "notification" },
          badge: activity.unread > 0,
          resizable: true,
          defaultSize: 360,
          ariaLabels: {
            drawerName: "Activity",
            triggerButton: activity.unread > 0 ? "Activity, with news" : "Activity",
            closeButton: "Close Activity",
            resizeHandle: "Resize Activity",
          },
          content: <ActivityPanel activity={activity} />,
        }]}
        activeDrawerId={activity.open ? "activity" : null}
        onDrawerChange={({ detail }) => activity.setOpen(detail.activeDrawerId === "activity")}
        ariaLabels={{
          navigation: "Main menu",
          navigationToggle: "Open the menu",
          navigationClose: "Close the menu",
          drawers: "Panels",
        }}
        contentType={OWN_HEADER.has(nav) ? "table" : "default"}
        content={sidePanel.connect(
          <>
            {OWN_HEADER.has(nav) ? content : (
              <ContentLayout
                header={(
                  <Header variant="h1" description={current?.description}>
                    {current?.label}
                  </Header>
                )}
              >
                {content}
              </ContentLayout>
            )}
            {details && (
              <MeetingPanel
                request={details}
                row={sessions.find((s) => s.session_id === details.id)}
                onClose={() => void closeDetails()}
                onChanged={reloadSessions}
                onUnsaved={noteUnsaved}
                clients={existingClients}
                projectsByClient={projectsByClient}
              />
            )}
          </>,
        )}
      />

      {onboardingOpen && (
        <OnboardingTour
          onClose={() => setOnboardingOpen(false)}
          onPage={(id, tab) => void navigate(id, tab)}
        />
      )}
    </I18nProvider>
  );
}
