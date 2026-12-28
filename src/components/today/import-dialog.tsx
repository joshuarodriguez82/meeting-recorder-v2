"use client";

import { useState } from "react";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api, type DailyBriefing } from "@/lib/api";

/** A briefing as text, which the AI takes apart. */
export function ImportDialog({ onDone, onClose }: {
  onDone: (briefing: DailyBriefing) => void;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      onDone(await api.importBriefing(text.trim()));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      visible
      size="large"
      header="Import a briefing"
      onDismiss={({ detail }) => {
        // A press beside the window must not lose what was pasted.
        if (!busy && detail.reason !== "overlay") onClose();
      }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} disabled={!text.trim()} onClick={() => void send()}>
            Import
          </Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <FormField
        stretch
        label="Briefing"
        description="The AI sorts it into priority, agenda, replies and notes. One AI call. What you have ticked off today stays ticked."
        errorText={error}
      >
        <Textarea
          autoFocus
          value={text}
          rows={16}
          disabled={busy}
          onChange={({ detail }) => setText(detail.value)}
          placeholder="Paste the text here"
        />
      </FormField>
    </Modal>
  );
}
