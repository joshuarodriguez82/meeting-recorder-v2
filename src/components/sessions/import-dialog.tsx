"use client";

import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import {
  IMPORT_EXTENSIONS, TRANSCRIPT_EXTENSIONS, fileNameOf, groupImportFiles,
  isImportable, isTranscript, isVideo, itemName, type ImportItem,
} from "@/lib/media-import";
import { toast } from "@/lib/notify";
import { Status } from "@/components/common/status";
import { Suggest } from "@/components/common/suggest";

const RECORDINGS = [...IMPORT_EXTENSIONS];
const TRANSCRIPTS = [...TRANSCRIPT_EXTENSIONS];

/** Say which files cannot be imported. */
export function noticeRejected(paths: string[]): void {
  const rejected = paths.filter((p) => !isImportable(p) && !isTranscript(p));
  if (!rejected.length) return;
  toast.error(
    rejected.length === 1
      ? `Can't import ${fileNameOf(rejected[0])}`
      : `Can't import ${rejected.length} of those files`,
    { description: "Use a video, an audio file, or a Teams or Zoom transcript (.vtt, .srt, .docx)." });
}

async function pick(kind: "any" | "transcript"): Promise<string[]> {
  try {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const transcripts = { name: "Transcripts (Teams or Zoom)", extensions: TRANSCRIPTS };
    const picked = await open({
      multiple: kind === "any",
      directory: false,
      title: kind === "any"
        ? "Choose recordings and transcripts to import" : "Choose the meeting's transcript",
      filters: kind === "any" ? [
        { name: "Recordings and transcripts", extensions: [...RECORDINGS, ...TRANSCRIPTS] },
        { name: "Video or audio", extensions: RECORDINGS },
        transcripts,
      ] : [transcripts],
    });
    return [picked ?? []].flat().filter(Boolean);
  } catch (e) {
    toast.error(`The file picker is not available: ${e instanceof Error ? e.message : e}`);
    return [];
  }
}

export function ImportDialog({
  open, onClose, onImported, clients, projectsByClient, items, setItems,
}: {
  open: boolean;
  onClose: () => void;
  /** Called once, with every meeting that was imported. */
  onImported: (ids: string[]) => void;
  clients: string[];
  projectsByClient: Record<string, string[]>;
  /** The meetings to import. Files dropped on the page are added here. */
  items: ImportItem[];
  setItems: React.Dispatch<React.SetStateAction<ImportItem[]>>;
}) {
  const [pasted, setPasted] = useState("");
  const [client, setClient] = useState("");
  const [project, setProject] = useState("");
  const [template, setTemplate] = useState("General");
  const [templates, setTemplates] = useState<string[]>(["General"]);
  const [processNow, setProcessNow] = useState(true);
  const [progress, setProgress] = useState<string | null>(null);
  const busy = progress !== null;

  useEffect(() => {
    if (!open) return;
    api.getTemplates()
      .then((t) => { if (t.length) setTemplates(t.map((x) => x.name)); })
      .catch(() => { /* General stays */ });
  }, [open]);

  const add = (paths: string[]) => {
    noticeRejected(paths);
    setItems((prev) => groupImportFiles(paths, prev).items);
  };
  const update = (i: number, patch: Partial<ImportItem>) =>
    setItems((prev) => prev.map((it, j) => (j === i ? { ...it, ...patch } : it)));

  const run = async () => {
    const imported: string[] = [];
    const failed: { item: ImportItem; error: string }[] = [];
    const notes: string[] = [];
    let slides = false;
    for (const [n, item] of items.entries()) {
      setProgress(items.length > 1
        ? `Importing ${n + 1} of ${items.length}: ${itemName(item)}`
        : isVideo(item.recording) ? "Taking the audio out of the video" : "Importing");
      try {
        const res = await api.importSession({
          file_path: item.recording,
          transcript_path: item.transcript,
          display_name: item.name.trim(),
          client: client.trim(),
          project: project.trim(),
          template,
          process: processNow,
        });
        imported.push(res.session_id);
        slides = slides || !!res.slides;
        for (const note of res.notes ?? []) {
          notes.push(items.length > 1 ? `${itemName(item)}: ${note}` : note);
        }
      } catch (e) {
        failed.push({ item, error: e instanceof Error ? e.message : String(e) });
      }
    }
    setProgress(null);

    if (imported.length) {
      // A client named here for the first time becomes one of the clients.
      const c = client.trim();
      if (c && !clients.some((x) => x.toLowerCase() === c.toLowerCase())) {
        api.setClientConfig(c, { export_folder: "" }).catch(() => {});
      }
      toast.success(imported.length === 1 ? "Imported" : `Imported ${imported.length} meetings`, {
        description: [
          !processNow ? "Open a meeting to process it when you are ready."
            : imported.length === 1
              ? "It is processed in the background. A long meeting can take several minutes."
              : "They are processed one after another in the background.",
          slides && "Slides and shared screens from the video are on the Screenshots tab.",
          ...notes,
        ].filter(Boolean).join(" "),
      });
      onImported(imported);
    }
    if (failed.length) {
      toast.error(
        failed.length === 1
          ? `Couldn't import ${itemName(failed[0].item)}`
          : `${failed.length} meetings couldn't be imported`,
        { description: failed.map((f) => `${itemName(f.item)}: ${f.error}`).join("\n") });
      // Only what failed stays, to put right and try again.
      setItems(failed.map((f) => f.item));
      return;
    }
    onClose();
    setItems([]);
    setPasted("");
    setClient("");
    setProject("");
    setTemplate("General");
    setProcessNow(true);
  };

  return (
    <Modal
      visible={open}
      size="large"
      header="Import recordings"
      onDismiss={() => { if (!busy) onClose(); }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          <Button
            variant="primary"
            loading={busy}
            disabled={!items.length}
            onClick={() => void run()}
          >
            {items.length > 1 ? `Import ${items.length} meetings` : "Import"}
          </Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
          {busy && <Status type="in-progress">{progress}</Status>}
        </SpaceBetween>
      )}
    >
      <SpaceBetween size="l">
        <Box color="text-body-secondary">
          For meetings recorded somewhere else: Teams or Zoom videos, audio
          files and transcripts. A transcript gives everyone&apos;s real
          names, and can be imported on its own.
        </Box>
        <SpaceBetween size="s">
          <Button iconName="upload" disabled={busy} onClick={async () => add(await pick("any"))}>
            Add files
          </Button>
          {!items.length && (
            <Box color="text-body-secondary">
              Or drop files anywhere on the Sessions page. A recording and a
              transcript with the same name become one meeting.
            </Box>
          )}
          <ul className="rows">
            {items.map((item, i) => (
              <li key={`${item.recording}|${item.transcript}`}>
                <div>
                  <Input
                    value={item.name}
                    onChange={({ detail }) => update(i, { name: detail.value })}
                    placeholder={itemName({ ...item, name: "" })}
                    ariaLabel="Meeting name"
                    autoComplete={false}
                    disabled={busy}
                  />
                  <Box variant="small" display="block">
                    Recording: {item.recording ? fileNameOf(item.recording) : "none"}
                  </Box>
                  <Box variant="small" display="block">
                    Transcript: {item.transcript ? fileNameOf(item.transcript) : "none"}{" "}
                    {!item.transcript ? (
                      <Button
                        variant="inline-link"
                        disabled={busy}
                        onClick={async () => {
                          const [t] = await pick("transcript");
                          if (t) update(i, { transcript: t });
                        }}
                      >
                        Add one for real names
                      </Button>
                    ) : item.recording && (
                      <Button
                        variant="inline-link"
                        disabled={busy}
                        onClick={() => update(i, { transcript: "" })}
                      >
                        Take out
                      </Button>
                    )}
                  </Box>
                </div>
                <Button
                  variant="icon"
                  iconName="close"
                  ariaLabel={`Remove ${itemName(item)} from the list`}
                  disabled={busy}
                  onClick={() => setItems((prev) => prev.filter((_, j) => j !== i))}
                />
              </li>
            ))}
          </ul>
          <Input
            value={pasted}
            onChange={({ detail }) => setPasted(detail.value)}
            onKeyDown={({ detail }) => {
              if (detail.key === "Enter" && pasted.trim()) {
                add([pasted.trim()]);
                setPasted("");
              }
            }}
            ariaLabel="File path"
            placeholder="Or paste a file path and press Enter"
            autoComplete={false}
            disabled={busy}
          />
        </SpaceBetween>
        {items.length > 1 && (
          <Box color="text-body-secondary">These apply to every meeting in the list:</Box>
        )}
        <Suggest
          label="Client" value={client} onChange={setClient} options={clients} disabled={busy}
        />
        <Suggest
          label="Project"
          value={project}
          onChange={setProject}
          options={client.trim()
            ? projectsByClient[client.trim().toLowerCase()] ?? []
            : [...new Set(Object.values(projectsByClient).flat())].sort()}
          disabled={busy}
        />
        <FormField label="Summary template">
          <Select
            selectedOption={{ value: template, label: template }}
            options={templates.map((t) => ({ value: t, label: t }))}
            onChange={({ detail }) => setTemplate(detail.selectedOption.value ?? "General")}
            disabled={busy}
          />
        </FormField>
        <Checkbox
          checked={processNow}
          onChange={({ detail }) => setProcessNow(detail.checked)}
          disabled={busy}
          description="In the background, the same as after a recording. Slides from a video are added first, so the summary can use them."
        >
          Transcribe and summarize now
        </Checkbox>
      </SpaceBetween>
    </Modal>
  );
}
