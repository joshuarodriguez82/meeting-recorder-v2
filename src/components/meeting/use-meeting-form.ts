"use client";

import { useState } from "react";
import { api, type SessionFull } from "@/lib/api";
import { toast } from "@/lib/notify";
import type { useMeeting } from "./use-meeting";

export interface MeetingForm {
  display_name: string;
  client: string;
  project: string;
  template: string;
  notes: string;
}

const EMPTY: MeetingForm = {
  display_name: "", client: "", project: "", template: "General", notes: "",
};

const fromMeeting = (m: SessionFull): MeetingForm => ({
  display_name: m.display_name || "",
  client: m.client || "",
  project: m.project || "",
  template: m.template || "General",
  notes: m.notes || "",
});

/**
 * What can be edited about a meeting. Only what was typed is held here,
 * so a refresh in the background shows new values without touching an
 * edit.
 */
export function useMeetingForm(m: ReturnType<typeof useMeeting>, clients: string[]) {
  const [edits, setEdits] = useState<Partial<MeetingForm>>({});
  const saved = m.meeting ? fromMeeting(m.meeting) : EMPTY;
  const values: MeetingForm = { ...saved, ...edits };
  const unsaved = (Object.keys(edits) as (keyof MeetingForm)[])
    .some((k) => edits[k] !== saved[k]);

  // Not one of the meeting's runs: processing takes minutes, and a name
  // or a note can be saved meanwhile.
  const [saving, setSaving] = useState(false);
  const save = async () => {
    if (!m.meeting || saving) return;
    const sent = edits;
    setSaving(true);
    try {
      await api.patchSession(m.meeting.session_id, sent);
      const client = (sent.client ?? "").trim();
      const known = clients.some((c) => c.trim().toLowerCase() === client.toLowerCase());
      if (client && !known) {
        // A client named here for the first time becomes one of the
        // clients. The meeting itself is saved already.
        await api.setClientConfig(client, { export_folder: "" })
          .catch((e) => console.warn("Could not add the new client", e));
      }
      toast.success("Saved");
      m.apply(sent);
      // What was typed while it was being saved stays an edit.
      setEdits((now) => Object.fromEntries(
        Object.entries(now).filter(([k, v]) => v !== sent[k as keyof MeetingForm])));
      await m.refresh();
    } catch (e) {
      toast.error(`The changes were not saved: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  return {
    values,
    unsaved,
    saving,
    edited: (k: keyof MeetingForm) => edits[k] !== undefined && edits[k] !== saved[k],
    set: (patch: Partial<MeetingForm>) => setEdits((now) => ({ ...now, ...patch })),
    save,
  };
}

export type MeetingFormState = ReturnType<typeof useMeetingForm>;
