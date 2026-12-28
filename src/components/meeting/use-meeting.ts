"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api, type ComposeLink, type SessionFull } from "@/lib/api";
import { isFinalizing } from "@/lib/meeting-state";
import { toast } from "@/lib/notify";
import { useRecordingStatus } from "@/lib/recording-status";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Emails that are web addresses only: in no mailbox until opened. */
export interface PreparedEmails {
  links: ComposeLink[];
  message: string;
}

// Kept outside the panel, by meeting. A run goes on after its meeting is
// closed, and opening it again must not offer to start a second one. The
// emails it prepared exist nowhere else until they are opened.
const runs = new Map<string, string>();
const prepared = new Map<string, PreparedEmails>();
const listeners = new Set<() => void>();
function put<T>(map: Map<string, T>, id: string, value: T | null) {
  if (value) map.set(id, value);
  else map.delete(id);
  for (const l of listeners) l();
}
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};
const useKept = <T,>(map: Map<string, T>, id: string) =>
  useSyncExternalStore(subscribe, () => map.get(id) ?? null, () => null);

/** How often to ask again while the backend is on this meeting. */
const POLL_MS = 4000;

/**
 * One meeting, kept current. For a component that is made anew for each
 * meeting, so an answer can never reach the panel of another one.
 *
 * `listed` is what the list says about it, as text. The page stays usable
 * beside the panel, so a rename or a processing run can come from there.
 */
export function useMeeting(id: string, listed: string, onChanged: () => void) {
  const [meeting, setMeeting] = useState<SessionFull | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const running = useKept(runs, id);
  const emails = useKept(prepared, id);
  const alive = useRef(true);
  const changed = useRef(onChanged);
  useEffect(() => { changed.current = onChanged; });

  // Several can be on their way. An older answer never replaces a newer.
  const asked = useRef(0);
  const shown = useRef(0);
  const reload = useCallback(async () => {
    asked.current += 1;
    const n = asked.current;
    const next = await api.getSessionFull(id);
    if (!alive.current || n < shown.current) return;
    shown.current = n;
    setMeeting(next);
    setFailed(null);
  }, [id]);
  const reloadQuietly = useCallback(() => reload().catch(() => {}), [reload]);

  useEffect(() => {
    alive.current = true;
    reload().catch((e) => { if (alive.current) setFailed(message(e)); });
    return () => { alive.current = false; };
  }, [reload]);

  // Something else changed it: the list, the end of its recording, or a
  // run that was started before this panel was opened.
  const { status, reachable } = useRecordingStatus();
  const recording = reachable && !!status?.is_recording && status.session_id === id;
  const mine = useRef(false);
  const before = useRef({ listed, recording, running });
  useEffect(() => {
    const was = before.current;
    before.current = { listed, recording, running };
    const ended = !!was.running && !running && !mine.current;
    if (was.listed !== listed || (was.recording && !recording) || ended) void reloadQuietly();
  }, [listed, recording, running, reloadQuietly]);

  // Saving after a stop, or a run in the background after a recording or
  // an import: ask until it is over, and say so.
  const saving = !!meeting && isFinalizing(meeting);
  const processing = !!meeting?.processing_now;
  useEffect(() => {
    if (!saving && !processing) return;
    let waiting = false;
    const timer = setInterval(async () => {
      if (waiting) return;
      waiting = true;
      await reloadQuietly(); // Busy when it fails. Ask again next time.
      waiting = false;
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [saving, processing, reloadQuietly]);

  const went = useRef({ saving, processing });
  const error = meeting?.finalize_status === "failed" ? meeting.finalize_error || "" : null;
  useEffect(() => {
    const was = went.current;
    went.current = { saving, processing };
    if (was.saving && !saving) {
      changed.current();
      if (error !== null) {
        toast.error("The audio could not be saved", { description: error || undefined });
      } else {
        toast.success("The recording is saved and ready to process");
      }
    }
    // A run from here says so itself.
    if (was.processing && !processing && !runs.has(id)) {
      changed.current();
      toast.success("Processing finished", {
        description: "Transcript, speakers and summary are ready.",
      });
    }
  }, [id, saving, processing, error]);

  /** After a change that is saved: show it here and in the lists. A
   *  refresh that fails says so, and never that the change did. */
  const refresh = useCallback(async () => {
    changed.current();
    await reload().catch((e) => {
      toast.warning("Saved, but the view could not be refreshed", { description: message(e) });
    });
  }, [reload]);

  /** Show what was just saved, whether or not a refresh works. */
  const apply = useCallback((saved: Partial<SessionFull>) => {
    setMeeting((now) => now && { ...now, ...saved });
  }, []);

  /** Run one thing at a time on this meeting. True when it worked. */
  const run = useCallback(async (
    kind: string, work: () => Promise<unknown>, done: string, failure: string,
  ): Promise<boolean> => {
    if (runs.has(id)) return false;
    mine.current = true;
    put(runs, id, kind);
    try {
      await work();
      if (done) toast.success(done);
      await refresh();
      return true;
    } catch (e) {
      toast.error(`${failure}: ${message(e)}`);
      // A part of it can have worked, and must not be done again.
      changed.current();
      await reloadQuietly();
      return false;
    } finally {
      put(runs, id, null);
      // After the effect above has seen it end.
      setTimeout(() => { mine.current = false; });
    }
  }, [id, refresh, reloadQuietly]);

  const setEmails = useCallback(
    (next: PreparedEmails | null) => put(prepared, id, next), [id]);
  return {
    meeting, failed, reload, refresh, apply, recording, running, run, emails, setEmails,
  };
}
