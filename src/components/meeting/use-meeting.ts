"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api, type SessionFull } from "@/lib/api";
import { isFinalizing } from "@/lib/meeting-state";
import { toast } from "@/lib/notify";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

// What each meeting is busy with. Outside the panel, because a run goes
// on after its meeting is closed, and opening it again must not offer to
// start a second one.
const runs = new Map<string, string>();
const listeners = new Set<() => void>();
function setRun(id: string, kind: string | null) {
  if (kind) runs.set(id, kind);
  else runs.delete(id);
  for (const l of listeners) l();
}
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => { listeners.delete(l); };
};

/** How often to ask again while the backend is on this meeting. */
const POLL_MS = 4000;

/**
 * One meeting, kept current. For a component that is made anew for each
 * meeting, so an answer can never reach the panel of another one.
 */
export function useMeeting(id: string, onChanged: () => void) {
  const [meeting, setMeeting] = useState<SessionFull | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const running = useSyncExternalStore(subscribe, () => runs.get(id) ?? null, () => null);
  const alive = useRef(true);
  const changed = useRef(onChanged);
  useEffect(() => { changed.current = onChanged; });

  const reload = useCallback(async () => {
    const next = await api.getSessionFull(id);
    if (alive.current) { setMeeting(next); setFailed(null); }
  }, [id]);

  useEffect(() => {
    alive.current = true;
    reload().catch((e) => { if (alive.current) setFailed(message(e)); });
    return () => { alive.current = false; };
  }, [reload]);

  // Saving after a stop, or a run in the background after a recording or
  // an import: ask until it is over, and say so.
  const saving = !!meeting && isFinalizing(meeting);
  const processing = !!meeting?.processing_now;
  useEffect(() => {
    if (!saving && !processing) return;
    const timer = setInterval(async () => {
      let next: SessionFull;
      try {
        next = await api.getSessionFull(id);
      } catch {
        return; // Busy. Ask again next time.
      }
      if (!alive.current) return;
      setMeeting(next);
      if (saving && !isFinalizing(next)) {
        changed.current();
        if (next.finalize_status === "failed") {
          toast.error("The audio could not be saved", {
            description: next.finalize_error || undefined,
          });
        } else {
          toast.success("The recording is saved and ready to process");
        }
      }
      if (processing && !next.processing_now) {
        changed.current();
        toast.success("Processing finished", {
          description: "Transcript, speakers and summary are ready.",
        });
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [id, saving, processing]);

  /** After a change that is saved: show it here and in the lists. A
   *  refresh that fails says so, and never that the change did. */
  const refresh = useCallback(async () => {
    changed.current();
    await reload().catch((e) => {
      toast.warning("Saved, but the view could not be refreshed", { description: message(e) });
    });
  }, [reload]);

  /** Run one thing at a time on this meeting. True when it worked. */
  const run = useCallback(async (
    kind: string, work: () => Promise<unknown>, done: string, failure: string,
  ): Promise<boolean> => {
    if (runs.has(id)) return false;
    setRun(id, kind);
    try {
      await work();
      if (done) toast.success(done);
      await refresh();
      return true;
    } catch (e) {
      toast.error(`${failure}: ${message(e)}`);
      return false;
    } finally {
      setRun(id, null);
    }
  }, [id, refresh]);

  const isOpen = useCallback(() => alive.current, []);
  return { meeting, failed, reload, refresh, running, run, isOpen };
}
