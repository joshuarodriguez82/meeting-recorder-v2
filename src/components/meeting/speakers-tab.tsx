import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Input from "@cloudscape-design/components/input";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type SessionFull, type Speaker } from "@/lib/api";
import { toast } from "@/lib/notify";
import { isUnattributed } from "@/lib/speakers";
import { counted } from "@/lib/table-prefs";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const named = (names: string[]) => (names.length > 1
  ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0] ?? "");

/** What an imported transcript taught the app about voices. */
function VoiceLearning({ meeting }: { meeting: SessionFull }) {
  const v = meeting.voice_learning;
  if (!v) return null;
  return v.state === "learned" && v.learned.length ? (
    <Alert type="success">
      Learned {v.learned.length === 1 ? "a voice" : `${v.learned.length} voices`} from
      this transcript: {named(v.learned.map((l) => l.name))}. They will be
      named by themselves in later calls.
    </Alert>
  ) : (
    <Alert type="info">
      No voices were saved from this transcript{v.reason ? `: ${v.reason}` : ""}. You
      can still name speakers here one at a time.
    </Alert>
  );
}

type Suggestion = Awaited<ReturnType<typeof api.speakerMergeSuggestions>>["suggestions"][number];
const keyOf = (s: Suggestion) => [s.into, ...s.absorb].sort().join("+");
// The words have to match the evidence: a name match is not a voice match.
const why = (s: Suggestion) => (
  s.reason === "same name" ? "have the same name, so this looks like one person split in two"
    : s.reason === "same known-speaker profile" ? "are both linked to the same known speaker"
      : "sound like the same person");

export function SpeakersTab({ meeting, onChanged }: {
  meeting: SessionFull;
  onChanged: () => Promise<void>;
}) {
  const id = meeting.session_id;
  const [selected, setSelected] = useState<string[]>([]);
  const [merging, setMerging] = useState(false);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [dismissed, setDismissed] = useState<string[]>([]);
  // Merged away here. Off the screen at once, even when the refresh
  // after a merge fails: their buttons could only fail.
  const [gone, setGone] = useState<string[]>([]);

  // Lines no voice matched come last. They are not a person.
  const speakers = Object.values(meeting.speakers)
    .filter((s) => !gone.includes(s.speaker_id))
    .sort((a, b) => Number(isUnattributed(a.speaker_id)) - Number(isUnattributed(b.speaker_id)));
  const total = speakers.length;

  useEffect(() => {
    if (total < 2) return;
    let live = true;
    // Without suggestions merging by hand still works.
    api.speakerMergeSuggestions(id)
      .then((r) => { if (live) setSuggestions(r.suggestions); })
      .catch(() => { if (live) setSuggestions([]); });
    return () => { live = false; };
  }, [id, total]);

  const present = new Set(speakers.map((s) => s.speaker_id));
  const open = suggestions.filter((s) =>
    [s.into, ...s.absorb].every((x) => present.has(x)) && !dismissed.includes(keyOf(s)));

  const merge = async (ids: string[]) => {
    setMerging(true);
    try {
      const { merge: done } = await api.mergeSpeakers(id, ids);
      toast.success(`Merged into ${done.display_name}`, {
        description: `${counted(done.segments_moved, ["line", "lines"])} moved.`,
      });
      setGone((g) => [...g, ...done.absorbed]);
      setSelected([]);
      setSuggestions([]);
      await onChanged();
    } catch (e) {
      toast.error("Those speakers could not be merged", { description: message(e) });
    } finally {
      setMerging(false);
    }
  };

  return (
    <SpaceBetween size="m">
      <VoiceLearning meeting={meeting} />
      <Box color="text-body-secondary">
        Choose a name to change it. The transcript shows it at once; the
        summary, actions and decisions when you make them again. Tick two or
        more to merge them into one person.
      </Box>
      {open.map((s) => (
        <Alert
          key={keyOf(s)}
          type="info"
          header={`${named(s.names)} ${why(s)}`}
          action={(
            <SpaceBetween direction="horizontal" size="xs">
              <Button loading={merging} onClick={() => void merge([s.into, ...s.absorb])}>
                {s.names.length > 2 ? `Merge all ${s.names.length}` : "Merge them"}
              </Button>
              <Button disabled={merging} onClick={() => setDismissed((d) => [...d, keyOf(s)])}>
                Different people
              </Button>
            </SpaceBetween>
          )}
        >
          {s.similarity != null && `${Math.round(s.similarity * 100)}% voice match`}
        </Alert>
      ))}
      {selected.length > 0 && (
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          <Button
            variant="primary"
            loading={merging}
            disabled={selected.length < 2}
            onClick={() => void merge(selected)}
          >
            Merge into one person
          </Button>
          <Button disabled={merging} onClick={() => setSelected([])}>Clear</Button>
          <Box>
            {selected.length} selected{selected.length < 2 && ". Tick one more to merge."}
          </Box>
        </SpaceBetween>
      )}
      <ul className="rows">
        {speakers.map((s) => (
          <SpeakerRow
            key={s.speaker_id}
            meetingId={id}
            speaker={s}
            lines={meeting.segments.filter((x) => x.speaker_id === s.speaker_id).length}
            onChanged={onChanged}
            selected={selected.includes(s.speaker_id)}
            onSelect={(on) => setSelected((all) => (on
              ? [...all, s.speaker_id] : all.filter((x) => x !== s.speaker_id)))}
            disabled={merging}
          />
        ))}
      </ul>
    </SpaceBetween>
  );
}

function SpeakerRow({ meetingId, speaker, lines, onChanged, selected, onSelect, disabled }: {
  meetingId: string;
  speaker: Speaker;
  lines: number;
  onChanged: () => Promise<void>;
  selected: boolean;
  onSelect: (on: boolean) => void;
  disabled: boolean;
}) {
  const id = speaker.speaker_id;
  const name = speaker.display_name || id;
  // The new name being typed, or null.
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Matched to a known voice, and nobody has said yes or no yet.
  const guess = speaker.profile_id && speaker.match_confidence != null
    && speaker.match_confirmed === false ? speaker.profile_id : null;

  const run = async (work: () => Promise<unknown>, failure: string) => {
    setBusy(true);
    try {
      await work();
      setDraft(null);
      await onChanged();
    } catch (e) {
      toast.error(`${failure}: ${message(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const rename = () => {
    const next = (draft ?? "").trim();
    if (!next || next === speaker.display_name) { setDraft(null); return; }
    void run(async () => {
      const r = await api.renameSpeaker(meetingId, id, next);
      // A voice that could not be saved needs saying: otherwise Known
      // Speakers stays empty for no visible reason.
      if (r.profile_action === "skipped") {
        toast.warning(`Renamed to "${next}", but the voice was not saved`, {
          description: r.profile_skip_reason ?? undefined,
        });
      } else {
        toast.success({
          created: `Saved the voice of "${next}". Later meetings will name them.`,
          linked: `Linked to the known speaker "${next}".`,
          refined: `Improved the saved voice of "${next}".`,
        }[r.profile_action]);
      }
    }, "The name was not changed");
  };

  return (
    <li>
      <Checkbox
        checked={selected}
        disabled={disabled}
        onChange={({ detail }) => onSelect(detail.checked)}
        ariaLabel={`Select ${name} for merging`}
      />
      <div>
        {draft !== null ? (
          <div
            className="inline-edit"
            // Before the panel sees it: here Escape is only "never mind".
            onKeyDownCapture={(e) => {
              if (e.key === "Escape") { e.stopPropagation(); setDraft(null); }
            }}
          >
            <Input
              autoFocus
              value={draft}
              ariaLabel={`New name for ${name}`}
              disabled={busy}
              onChange={({ detail }) => setDraft(detail.value)}
              onKeyDown={({ detail }) => { if (detail.key === "Enter") rename(); }}
            />
            <Button loading={busy} onClick={rename}>Save name</Button>
            <Button variant="link" disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
          </div>
        ) : (
          <SpaceBetween direction="horizontal" size="xs" alignItems="center">
            <Button
              variant="inline-link"
              iconName="edit"
              iconAlign="right"
              ariaLabel={`Rename ${name}`}
              onClick={() => setDraft(speaker.display_name)}
            >
              {name}
            </Button>
            {guess && (
              <Badge color="blue">
                Likely match, {Math.round((speaker.match_confidence ?? 0) * 100)}%
              </Badge>
            )}
          </SpaceBetween>
        )}
        <Box variant="small" display="block">
          {[id, counted(lines, ["line", "lines"]),
            speaker.match_confirmed && speaker.profile_id && "known speaker"]
            .filter(Boolean).join(" · ")}
        </Box>
        {guess && draft === null && (
          <SpaceBetween direction="horizontal" size="xs">
            <Button
              loading={busy}
              onClick={() => void run(async () => {
                await api.confirmSpeakerMatch(meetingId, id, guess);
                toast.success(`Confirmed: this is ${name}`);
              }, "The match was not confirmed")}
            >
              Yes, this is {name}
            </Button>
            <Button
              disabled={busy}
              onClick={() => void run(async () => {
                await api.rejectSpeakerMatch(meetingId, id);
                toast.info(`Back to ${id}. You can name them yourself now.`);
              }, "The match was not removed")}
            >
              Not them
            </Button>
          </SpaceBetween>
        )}
      </div>
    </li>
  );
}
