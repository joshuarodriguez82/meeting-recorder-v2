"use client";

import { useEffect, useEffectEvent, useRef, useState } from "react";
import { api, type Meeting, type RecordingStatus } from "@/lib/api";
import { nativeNotify } from "@/lib/native-notify";
import { toast } from "@/lib/notify";
import {
  changedDetails, mergeDetails, type SessionDetails,
} from "@/lib/session-details";
import { isoDay } from "@/lib/short-date";

/** What a calendar invite brings to a recording besides its name. */
interface Invite {
  attendees: string[];
  organizer: string;
  /** When the meeting should be over, for the watchdog. */
  scheduledEnd: string | null;
}

const EMPTY: SessionDetails = { display_name: "", client: "", project: "", template: "General" };
const NO_INVITE: Invite = { attendees: [], organizer: "", scheduledEnd: null };

const autoStopped = (code: string) => code.endsWith("_stop") || code === "hard_cap_hit";

/**
 * The details of the next recording, or of the one in progress.
 *
 * While one runs, the form can hold something else when it appears: what
 * the last meeting left in it, or nothing at all when the screen was just
 * opened. So it takes the recording's own details first, and only a field
 * that was changed since is saved. Saving all of them wrote the last
 * meeting's client over an auto-recorded one's.
 *
 * Whether something is recording is only ever read from `status`. A copy
 * of it kept here once said "idle" while a recording ran on.
 */
export function useRecordForm(
  status: RecordingStatus | null,
  onEnded: (id: string, name: string) => void,
) {
  const [details, setDetails] = useState<SessionDetails>(EMPTY);
  const [invite, setInvite] = useState<Invite>(NO_INVITE);
  const [activeId, setActiveId] = useState<string | null>(null);

  const saved = useRef<SessionDetails | null>(null);
  // The calendar meeting the form was filled in for.
  const pickedFor = useRef<Pick<Meeting, "subject" | "start"> | null>(null);
  // The client that was suggested for it, as against one the user chose.
  const suggested = useRef("");
  // What Start sent. The recording shows up a moment later, and whatever
  // is typed in between is an edit too.
  const startedWith = useRef<SessionDetails | null>(null);

  const saveEdits = async (id: string, form: SessionDetails) => {
    const before = saved.current;
    const edits = before && changedDetails(before, form);
    if (!edits) return;
    await api.patchSession(id, edits)
      .then(() => {
        // Nothing to note once another recording has taken over.
        if (saved.current === before) saved.current = { ...before, ...edits };
      })
      .catch(() => { /* saved with the next change, or when it stops */ });
  };
  const saveNow = useEffectEvent((id: string) => { void saveEdits(id, details); });
  const begin = useEffectEvent(() => {
    saved.current = startedWith.current ?? details;
    startedWith.current = null;
  });
  const take = useEffectEvent((id: string, stored: SessionDetails) => {
    // The same meeting and not just the same name: a "Sync" can come
    // twice a day. The browser's calendar and Outlook differ by minutes.
    const picked = pickedFor.current;
    const prepared = !!picked
      && picked.subject.trim().slice(0, 120) === status?.auto_record_subject
      && Math.abs(Date.parse(picked.start)
        - Date.parse(status?.auto_record_start ?? "")) <= 5 * 60_000;
    const merged = mergeDetails(saved.current, details, stored, prepared);
    saved.current = stored;
    setDetails(merged);
    // At once: the form can hold these already, and then nothing changes
    // that would save them.
    void saveEdits(id, merged);
  });
  const end = useEffectEvent((id: string) => {
    saveNow(id);
    // The next meeting is another one. Its attendees and organiser name
    // the speakers, so the last one's must not stay.
    saved.current = null;
    pickedFor.current = null;
    suggested.current = "";
    setDetails((now) => ({ ...EMPTY, template: now.template }));
    setInvite(NO_INVITE);
    return details.display_name;
  });
  const leave = useEffectEvent(() => { if (activeId) saveNow(activeId); });
  // The timer below is dropped when another screen is opened.
  useEffect(() => () => leave(), []);

  useEffect(() => {
    if (!activeId) return;
    let current = true;
    begin();
    api.getSessionFull(activeId)
      .then((s) => {
        if (current) {
          take(activeId, {
            display_name: s.display_name || "", client: s.client || "",
            project: s.project || "", template: s.template || "General",
          });
        }
      })
      .catch(() => { /* what is changed from here on is still saved */ });
    return () => { current = false; };
  }, [activeId]);

  const recording = !!status?.is_recording;
  useEffect(() => {
    if (!recording || !activeId) return;
    const timer = setTimeout(() => saveNow(activeId), 600);
    return () => clearTimeout(timer);
  }, [details, activeId, recording]);

  // What each poll says is new: a recording that began, here or from the
  // calendar, one that ended, or one that took over from another.
  const was = useRef<boolean | null>(null);
  const notified = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!status) return; // Not asked yet, or not answering. Assume nothing.
    const warnings = status.warnings ?? [];
    const before = was.current;
    was.current = status.is_recording;
    if (status.is_recording && !before) notified.current = new Set();
    for (const w of warnings) {
      if (notified.current.has(w.code)) continue;
      notified.current.add(w.code);
      void nativeNotify(
        autoStopped(w.code) ? "Recording auto-stopped" : "Recording warning", w.message);
    }

    if (before !== status.is_recording) {
      if (status.is_recording) {
        const subject = status.auto_record_subject;
        if (subject) {
          setDetails((now) => (now.display_name.trim() ? now : { ...now, display_name: subject }));
        }
        if (status.session_id) setActiveId(status.session_id);
      } else {
        if (activeId) onEnded(activeId, end(activeId));
        setActiveId(null);
        // Nobody was watching: that is why it stopped by itself.
        const why = warnings.find((w) => autoStopped(w.code));
        if (why && before) {
          toast.warning("Recording auto-stopped", { description: why.message });
        }
      }
    }
    // One can follow another between two polls. Without this an edit went
    // to the meeting that was over.
    if (status.is_recording && status.session_id && status.session_id !== activeId) {
      if (activeId) {
        end(activeId);
        notified.current = new Set();
      }
      setActiveId(status.session_id);
    }
  }, [status, activeId, onEnded]);

  /** Change a field. A project belongs to its client, so it goes when the
   *  client changes. */
  const set = (patch: Partial<SessionDetails>) => {
    if (patch.client !== undefined) suggested.current = "";
    setDetails((now) => ({
      ...now,
      ...(patch.client !== undefined && patch.client !== now.client ? { project: "" } : {}),
      ...patch,
    }));
  };

  /** Fill the form from a calendar meeting. A client the user chose
   *  stays; one suggested for the meeting picked before does not. */
  const use = (m: Meeting, client: string | null, project = "") => {
    pickedFor.current = m;
    setInvite({
      attendees: m.attendees || [],
      organizer: m.organizer || "",
      scheduledEnd: m.end || null,
    });
    const chosen = details.client === suggested.current ? "" : details.client;
    const next = client || chosen;
    suggested.current = client && client !== chosen ? client : "";
    setDetails((now) => ({
      ...now,
      display_name: `${m.subject} - ${isoDay(new Date(m.start))}`,
      client: next,
      project: project || (next === now.client ? now.project : ""),
    }));
  };

  return {
    details, invite, activeId, set, use,
    /** The user chose the client, so nothing is suggested over it. */
    hasOwnClient: () => !!details.client.trim() && details.client !== suggested.current,
    starting: () => { startedWith.current = details; },
    notStarted: () => { startedWith.current = null; },
    /** Save what was typed just now. Stopping doesn't wait long for it. */
    flush: () => (activeId ? Promise.race([
      saveEdits(activeId, details),
      new Promise<void>((done) => { setTimeout(done, 1500); }),
    ]) : Promise.resolve()),
  };
}

export type RecordForm = ReturnType<typeof useRecordForm>;
