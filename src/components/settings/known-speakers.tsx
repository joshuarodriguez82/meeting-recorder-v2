"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Input from "@cloudscape-design/components/input";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type SpeakerProfile } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import type { Column } from "@/lib/fit-columns";
import { counted } from "@/lib/table-prefs";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { DataTable } from "@/components/common/data-table";
import { useLoaded } from "@/lib/use-loaded";

const why = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The voices the app knows. Kept on this computer only. */
export function KnownSpeakers() {
  const { data, error, loading, again } = useLoaded(api.listSpeakerProfiles);
  const [picked, setPicked] = useState<string[]>([]);
  const [renaming, setRenaming] = useState<string | null>(null);
  const people = data ?? [];
  // One deleted meanwhile no longer counts.
  const selected = picked.filter((id) => people.some((p) => p.profile_id === id));

  const remove = async (p: SpeakerProfile) => {
    if (!(await confirmDialog(
      `The app forgets the voice of ${p.display_name}. Meetings keep the name.`,
      { title: "Delete this voice?" },
    ))) return;
    try {
      await api.deleteSpeakerProfile(p.profile_id);
      toast.success(`Deleted "${p.display_name}"`);
      await again();
    } catch (e) {
      toast.error(`"${p.display_name}" was not deleted: ${why(e)}`);
    }
  };

  const columns: Column<SpeakerProfile>[] = [
    {
      id: "pick", header: "Merge", width: 90, stays: true,
      cell: (p) => (
        <Checkbox
          ariaLabel={`Select ${p.display_name}`}
          checked={selected.includes(p.profile_id)}
          onChange={({ detail }) => setPicked(detail.checked
            ? [...selected, p.profile_id] : selected.filter((id) => id !== p.profile_id))}
        />
      ),
    },
    {
      id: "name", header: "Name", isRowHeader: true, sortingField: "display_name",
      cell: (p) => (renaming === p.profile_id ? (
        <Rename
          person={p}
          onDone={() => setRenaming(null)}
          onRenamed={async () => { setRenaming(null); await again(); }}
        />
      ) : (
        <div className="inline-edit">
          {p.display_name}
          <Button
            variant="inline-icon" iconName="edit"
            ariaLabel={`Rename ${p.display_name}`}
            onClick={() => setRenaming(p.profile_id)}
          />
        </div>
      )),
    },
    { id: "meetings", header: "Meetings", width: 120, sortingField: "session_count", cell: (p) => p.session_count },
    {
      id: "confirmed", header: "Confirmed", width: 130, brief: (p) => `confirmed ${counted(p.confirmation_count, ["time", "times"])}`, sortingField: "confirmation_count",
      cell: (p) => p.confirmation_count,
    },
    { id: "updated", header: "Updated", width: 160, sortingField: "updated_at", brief: (p) => `updated ${shortDate(p.updated_at)}`, cell: (p) => shortDate(p.updated_at) },
    {
      id: "actions", header: "Actions", width: 95,
      cell: (p) => (
        <Button
          variant="inline-icon" iconName="remove"
          ariaLabel={`Delete ${p.display_name}`}
          onClick={() => void remove(p)}
        />
      ),
    },
  ];

  return (
    <DataTable
      id="known-speakers"
      section
      plainWhenShort
      title="Known speakers"
      description="Voices the app has learned, so it can name people in new meetings. They stay on this computer."
      noun={["speaker", "speakers"]}
      items={people}
      rowId={(p) => p.profile_id}
      columns={columns}
      defaultSort={{ columnId: "updated", descending: true }}
      searchText={(p) => p.display_name}
      searchPlaceholder="Find a speaker"
      loading={loading && !data}
      empty={error ? `They could not be loaded: ${why(error)}`
        : "None yet. Name a speaker in a processed meeting to add one."}
      footer={selected.length > 1 && (
        <Merge
          ids={selected}
          onCancel={() => setPicked([])}
          onMerged={async () => { setPicked([]); await again(); }}
        />
      )}
    />
  );
}

function Rename({ person, onDone, onRenamed }: {
  person: SpeakerProfile;
  onDone: () => void;
  onRenamed: () => Promise<void>;
}) {
  const [name, setName] = useState(person.display_name);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const to = name.trim();
    if (busy) return;
    if (!to || to === person.display_name) { onDone(); return; }
    setBusy(true);
    try {
      await api.renameSpeakerProfile(person.profile_id, to);
      toast.success(`Renamed "${person.display_name}" to "${to}"`);
      await onRenamed();
    } catch (e) {
      toast.error(`"${person.display_name}" was not renamed: ${why(e)}`);
      setBusy(false);
    }
  };
  return (
    <div className="inline-edit">
      <Input
        value={name}
        onChange={({ detail }) => setName(detail.value)}
        onKeyDown={({ detail }) => {
          if (detail.key === "Enter") void save();
          if (detail.key === "Escape") onDone();
        }}
        ariaLabel={`New name for ${person.display_name}`}
        autoFocus
        autoComplete={false}
      />
      <Button loading={busy} onClick={() => void save()}>Save</Button>
      <Button variant="link" disabled={busy} onClick={onDone}>Cancel</Button>
    </div>
  );
}

/** For one person who was named in two ways. */
function Merge({ ids, onCancel, onMerged }: {
  ids: string[];
  onCancel: () => void;
  onMerged: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const merge = async () => {
    const to = name.trim();
    if (!to || busy) return;
    setBusy(true);
    try {
      await api.mergeSpeakerProfiles(ids, to);
      toast.success(`Merged ${ids.length} profiles into "${to}"`);
      await onMerged();
    } catch (e) {
      toast.error(`They were not merged: ${why(e)}`);
      setBusy(false);
    }
  };
  return (
    <SpaceBetween size="xs">
      <Box>
        <strong>Merge {ids.length} speakers into one.</strong> For one person who has two names here.
        This can&apos;t be undone.
      </Box>
      <div className="inline-edit">
        <Input
          value={name}
          onChange={({ detail }) => setName(detail.value)}
          onKeyDown={({ detail }) => { if (detail.key === "Enter") void merge(); }}
          ariaLabel="Name for the merged profile"
          placeholder="Name for the merged profile"
          autoComplete={false}
        />
        <Button loading={busy} disabled={!name.trim()} onClick={() => void merge()}>Merge</Button>
        <Button variant="link" disabled={busy} onClick={onCancel}>Cancel</Button>
      </div>
    </SpaceBetween>
  );
}
