"use client";

import { useState, type ReactNode } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Link from "@cloudscape-design/components/link";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import type { TableProps } from "@cloudscape-design/components/table";
import type { TemplateEntry } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { toast } from "@/lib/notify";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { useLoaded } from "@/lib/use-loaded";

export type Prompt = Pick<TemplateEntry, "name" | "prompt" | "is_default" | "default_prompt">;

export interface PromptCalls {
  load: () => Promise<Prompt[]>;
  save: (name: string, prompt: string) => Promise<unknown>;
  remove: (name: string) => Promise<unknown>;
  reset: (name: string) => Promise<Prompt>;
}

const why = (e: unknown) => (e instanceof Error ? e.message : String(e));
const isEdited = (p: Prompt) =>
  p.is_default && p.default_prompt !== null && p.prompt !== p.default_prompt;

/**
 * Instructions for the AI, by name: those that came with the app, which
 * can be changed and put back, and your own.
 */
export function PromptLibrary({
  id, title, description, noun, calls, nameExample, promptHelp,
}: {
  id: string;
  title: string;
  description: string;
  noun: readonly [string, string];
  calls: PromptCalls;
  nameExample: string;
  promptHelp: ReactNode;
}) {
  const { data, error, loading, again } = useLoaded(calls.load);
  // "new", or the one that is open.
  const [open, setOpen] = useState<Prompt | "new" | null>(null);

  const remove = async (p: Prompt) => {
    if (!(await confirmDialog(
      p.is_default
        ? `Hide "${p.name}"? It came with the app and can be brought back later.`
        : `Delete "${p.name}"? This can't be undone.`,
      { title: p.is_default ? `Hide ${noun[0]}` : `Delete ${noun[0]}` },
    ))) return;
    try {
      await calls.remove(p.name);
      toast.success(`${noun[0][0].toUpperCase()}${noun[0].slice(1)} ${p.is_default ? "hidden" : "deleted"}`);
      void again();
    } catch (e) {
      toast.error(`"${p.name}" was not removed: ${why(e)}`);
    }
  };

  const reset = async (p: Prompt) => {
    if (!(await confirmDialog(
      `Put "${p.name}" back to what came with the app? Your changes are lost.`,
      { title: `Reset ${noun[0]}` },
    ))) return;
    try {
      setOpen(await calls.reset(p.name));
      toast.success("Reset to default");
      void again();
    } catch (e) {
      toast.error(`"${p.name}" was not reset: ${why(e)}`);
    }
  };

  const columns: TableProps.ColumnDefinition<Prompt>[] = [
    {
      id: "name", header: "Name", width: 260, isRowHeader: true,
      cell: (p) => (
        <SpaceBetween direction="horizontal" size="xs" alignItems="center">
          <Link href="#" onFollow={(e) => { e.preventDefault(); setOpen(p); }}>{p.name}</Link>
          {!p.is_default && <Badge color="blue">yours</Badge>}
          {isEdited(p) && <Badge>edited</Badge>}
        </SpaceBetween>
      ),
    },
    {
      id: "prompt", header: "Instructions",
      cell: (p) => <div className="two-lines">{p.prompt}</div>,
    },
    {
      id: "actions", header: "Actions", width: 110,
      cell: (p) => (
        <div className="row-actions">
          {isEdited(p) && (
            <Button
              variant="inline-icon" iconName="undo"
              ariaLabel={`Reset ${p.name} to its default`}
              onClick={() => void reset(p)}
            />
          )}
          <Button
            variant="inline-icon" iconName={p.is_default ? "close" : "remove"}
            ariaLabel={`${p.is_default ? "Hide" : "Delete"} ${p.name}`}
            onClick={() => void remove(p)}
          />
        </div>
      ),
    },
  ];

  return (
    <>
      <DataTable
        id={id}
        section
        plainWhenShort
        title={title}
        description={description}
        noun={noun}
        items={data ?? []}
        rowId={(p) => p.name}
        columns={columns}
        searchText={(p) => `${p.name} ${p.prompt}`}
        searchPlaceholder={`Find a ${noun[0]}`}
        loading={loading && !data}
        empty={error ? `These could not be loaded: ${why(error)}` : `No ${noun[1]}. Add one with New.`}
        actions={<Button iconName="add-plus" onClick={() => setOpen("new")}>New {noun[0]}</Button>}
      />
      {open && (
        <PromptDialog
          key={open === "new" ? "" : open.name}
          prompt={open === "new" ? null : open}
          noun={noun[0]}
          nameExample={nameExample}
          help={promptHelp}
          onClose={() => setOpen(null)}
          onSave={async (name, text) => {
            await calls.save(name, text);
            toast.success(`Saved "${name}"`);
            setOpen(null);
            void again();
          }}
        />
      )}
    </>
  );
}

function PromptDialog({ prompt, noun, nameExample, help, onClose, onSave }: {
  prompt: Prompt | null;
  noun: string;
  nameExample: string;
  help: ReactNode;
  onClose: () => void;
  onSave: (name: string, text: string) => Promise<void>;
}) {
  const [name, setName] = useState(prompt?.name ?? "");
  const [text, setText] = useState(prompt?.prompt ?? "");
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState("");
  const save = async () => {
    setSaving(true);
    setProblem("");
    try {
      await onSave(name.trim(), text.trim());
    } catch (e) {
      setProblem(why(e));
      setSaving(false);
    }
  };
  // Closing by a slip would lose what was written.
  const close = async () => {
    const changed = text !== (prompt?.prompt ?? "") || name !== (prompt?.name ?? "");
    if (!changed || await confirmDialog(
      "Your changes have not been saved.", { title: "Close without saving?" })) onClose();
  };
  return (
    <Modal
      visible
      size="large"
      header={prompt ? prompt.name : `New ${noun}`}
      onDismiss={() => void close()}
      footer={(
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" onClick={() => void close()}>Cancel</Button>
            <Button
              variant="primary"
              loading={saving}
              disabled={!name.trim() || !text.trim()}
              onClick={() => void save()}
            >
              {prompt ? "Save" : "Create"}
            </Button>
          </SpaceBetween>
        </Box>
      )}
    >
      <SpaceBetween size="l">
        {problem && <Alerted header="It was not saved">{problem}</Alerted>}
        {!prompt && (
          <FormField label="Name" constraintText="It can't be changed later.">
            <Input
              value={name}
              onChange={({ detail }) => setName(detail.value)}
              placeholder={nameExample}
              autoFocus
              autoComplete={false}
            />
          </FormField>
        )}
        <FormField label="Instructions" constraintText={help} stretch>
          <Textarea value={text} onChange={({ detail }) => setText(detail.value)} rows={16} />
        </FormField>
      </SpaceBetween>
    </Modal>
  );
}
