"use client";

import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { api, type Meeting } from "@/lib/api";
import { toast } from "@/lib/notify";
import { autoRecordBlock, type Blocklist } from "@/lib/upcoming";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

export type CalendarState = Awaited<ReturnType<typeof api.isCalendarAvailable>>;
type Extension = Awaited<ReturnType<typeof api.getExtensionInfo>>;
type NextEvent = Awaited<ReturnType<typeof api.getAutoRecordStatus>>["next_event"];

/**
 * Around the meetings in the calendar: where they came from, and which of
 * them record by themselves. The meetings are the shell's, so they are
 * still there after a look at another screen.
 */
export function useCalendar(meetings: Meeting[], onRefresh: (silent?: boolean) => void) {
  const [state, setState] = useState<CalendarState | null>(null);
  useEffect(() => {
    let live = true;
    api.isCalendarAvailable()
      .catch(() => ({ available: false }))
      .then((s) => { if (live) setState(s); });
    return () => { live = false; };
  }, []);

  // Which extension read them and what its last capture did. Missing
  // detail and an old extension look the same without it.
  const [extension, setExtension] = useState<Extension | null>(null);
  const [capture, setCapture] = useState<Record<string, unknown> | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([api.getExtensionInfo(), api.getCaptureDiagnostics().catch(() => null)])
      .then(([info, found]) => {
        if (!live) return;
        setExtension(info);
        setCapture(found?.available ? found.diag : null);
      })
      .catch(() => { if (live) setExtension(null); });
    return () => { live = false; };
  }, [meetings.length]);

  const [blocklist, setBlocklist] = useState<Blocklist>({ subjects: [], patterns: [] });
  const loadBlocklist = useCallback(() => api.getAutoRecordBlocklist()
    .then((r) => setBlocklist({ subjects: r.subjects, patterns: r.patterns || [] }))
    .catch(() => {}), []);

  // People come back here after accepting an invite, or a change in
  // Settings. Not more often than Outlook takes well.
  const refresh = useEffectEvent(() => onRefresh(true));
  useEffect(() => {
    void loadBlocklist();
    let last = Date.now();
    const back = () => {
      if (Date.now() - last < 30_000) return;
      last = Date.now();
      refresh();
      void loadBlocklist();
    };
    window.addEventListener("focus", back);
    return () => window.removeEventListener("focus", back);
  }, [loadBlocklist]);

  const [autoRecord, setAutoRecord] = useState(false);
  const [saving, setSaving] = useState(false);
  const [next, setNext] = useState<NextEvent>(null);
  useEffect(() => {
    let live = true;
    const ask = () => api.getAutoRecordStatus()
      .then((s) => { if (live) setNext(s.next_event); })
      .catch(() => { /* asked again soon */ });
    api.getSettings()
      .then((s) => { if (live) setAutoRecord(!!s.auto_record_enabled); })
      .catch(() => {});
    void ask();
    const timer = setInterval(ask, 30_000);
    return () => { live = false; clearInterval(timer); };
  }, []);

  const switchAutoRecord = async (on: boolean, recording: boolean) => {
    if (on && recording) {
      toast.info("Stop the current recording before turning on auto-record.");
      return;
    }
    setAutoRecord(on);
    setSaving(true);
    try {
      await api.saveSettings({ ...await api.getSettings(), auto_record_enabled: on });
      toast.success(on ? "Auto-record on" : "Auto-record off");
      const s = await api.getAutoRecordStatus().catch(() => null);
      if (s) setNext(s.next_event);
    } catch (e) {
      setAutoRecord(!on);
      toast.error(`Auto-record was not changed: ${message(e)}`);
    } finally {
      setSaving(false);
    }
  };

  /** Turn a meeting, and the series it belongs to, off or on again. */
  const toggleBlock = async (m: Meeting) => {
    const off = autoRecordBlock(m, blocklist)?.why === "subject";
    try {
      const r = off
        ? await api.removeAutoRecordBlocklist(m.subject)
        : await api.addAutoRecordBlocklist(m.subject);
      setBlocklist({ subjects: r.subjects, patterns: r.patterns || [] });
      toast.success(off
        ? "Auto-record re-enabled for this meeting"
        : "Won't auto-record this meeting anymore");
    } catch (e) {
      toast.error(`Auto-record was not changed: ${message(e)}`);
    }
  };

  return {
    state, extension, capture, blocklist, toggleBlock,
    autoRecord, saving, next, switchAutoRecord,
  };
}

export type Calendar = ReturnType<typeof useCalendar>;
