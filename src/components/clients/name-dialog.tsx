"use client";

import { useState, type ReactNode } from "react";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { isMerge, isRenameable, normalizeName, pluralMeetings } from "@/lib/client-admin";
import { Status } from "@/components/common/status";

/** Asks for one name. `onDone` throws what went wrong. */
export function NameDialog({
  title, label, start = "", placeholder, button, note, onDone, onClose,
}: {
  title: string;
  label: string;
  start?: string;
  placeholder?: string;
  button: (name: string) => string;
  note: (name: string) => ReactNode;
  onDone: (name: string) => Promise<void>;
  onClose: () => void;
}) {
  const [text, setText] = useState(start);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const name = text.trim();
  const ready = isRenameable(start, name);
  const done = async () => {
    if (!ready || busy) return;
    setBusy(true);
    setError("");
    try {
      await onDone(name);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      visible
      header={title}
      onDismiss={() => { if (!busy) onClose(); }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} disabled={!ready} onClick={() => void done()}>
            {button(name)}
          </Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <SpaceBetween size="m">
        <FormField label={label} errorText={error}>
          <Input
            autoFocus
            value={text}
            placeholder={placeholder}
            autoComplete={false}
            onChange={({ detail }) => setText(detail.value)}
            onKeyDown={(e) => {
              if (e.detail.key !== "Enter") return;
              // Or the same press lands on a button of the next dialog.
              e.preventDefault();
              void done();
            }}
          />
        </FormField>
        <div>{note(name)}</div>
      </SpaceBetween>
    </Modal>
  );
}

/**
 * Renames a client or a project. A name that is taken folds the two
 * together, which can't be undone with a button, so the button says so
 * before it is pressed.
 */
export function RenameDialog({ what, name, taken, meetings, onRename, onClose }: {
  what: "client" | "project";
  name: string;
  /** Every name there is, this one too. */
  taken: string[];
  meetings: number;
  onRename: (next: string, merge: boolean) => Promise<void>;
  onClose: () => void;
}) {
  const merges = (next: string) => isMerge(name, next, taken);
  /** As it is written already, so that no second spelling comes of it. */
  const spelled = (next: string) => (merges(next)
    ? taken.find((n) => normalizeName(n) === normalizeName(next)) ?? next : next);
  return (
    <NameDialog
      title={`Rename ${name}`}
      label={what === "client" ? "Client name" : "Project name"}
      start={name}
      button={(next) => (merges(next) ? "Merge" : "Rename")}
      note={(next) => (merges(next) ? (
        <Status type="warning">
          {spelled(next)} already exists, so the two become one.{" "}
          {what === "client"
            ? `Every meeting and document of ${name} moves there, and ${spelled(next)} keeps its own folders.`
            : `${pluralMeetings(meetings)} of ${name} move there.`}
          {" "}Nothing is deleted, but it can&apos;t be undone.
        </Status>
      ) : (
        <>
          {what === "client"
            ? "Its meetings and documents move to the new name."
            : `Its ${pluralMeetings(meetings)} move to the new name.`}
          {" "}A name that already exists merges the two.
        </>
      ))}
      onDone={(next) => onRename(spelled(next), merges(next))}
      onClose={onClose}
    />
  );
}
