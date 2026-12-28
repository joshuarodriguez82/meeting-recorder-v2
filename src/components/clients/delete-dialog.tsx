"use client";

import { useState, type ReactNode } from "react";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { Alerted } from "@/components/common/alerted";

/** Asks before a client or project goes. Neither ever takes a recording. */
export function DeleteDialog({ name, children, option, onDelete, onClose }: {
  name: string;
  children: ReactNode;
  option?: { label: string; description: string };
  onDelete: (withOption: boolean) => Promise<void>;
  onClose: () => void;
}) {
  const [on, setOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      await onDelete(on);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      visible
      header={`Delete ${name}?`}
      onDismiss={() => { if (!busy) onClose(); }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} onClick={() => void run()}>Delete</Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <SpaceBetween size="m">
        <div><strong>No recording is deleted.</strong> {children}</div>
        {option && (
          <Checkbox
            checked={on}
            disabled={busy}
            onChange={({ detail }) => setOn(detail.checked)}
            description={option.description}
          >
            {option.label}
          </Checkbox>
        )}
        {error && <Alerted header={`${name} was not deleted`}>{error}</Alerted>}
      </SpaceBetween>
    </Modal>
  );
}
