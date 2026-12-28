"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea, { type TextareaProps } from "@cloudscape-design/components/textarea";
import { api } from "@/lib/api";
import { insertStamp } from "@/lib/insert-stamp";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

const SAVE_AFTER_MS = 600;

/**
 * Notes during the call: the same Notes the meeting has afterwards. The
 * summary and the Co-Pilot read them.
 *
 * They go to the recording in progress and not to its file, because
 * stopping writes the recording over that file.
 */
export function CallNotes({ open, onClose, recording, elapsedS, sessionId }: {
  /** A new object each time they are asked for. */
  open: object | null;
  onClose: () => void;
  recording: boolean;
  elapsedS: number;
  sessionId: string | null;
}) {
  const [text, setText] = useState("");
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  // What the server had last. Sent along, so what the Co-Pilot added
  // meanwhile is kept and not written over.
  const base = useRef("");
  const pending = useRef<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const field = useRef<TextareaProps.Ref>(null);
  const box = useRef<HTMLDivElement>(null);
  const session = useRef(sessionId);
  useEffect(() => { if (sessionId) session.current = sessionId; }, [sessionId]);

  const save = useCallback(async () => {
    const value = pending.current;
    if (value === null) return;
    pending.current = null;
    setState("saving");
    try {
      const { notes } = await api.saveRecordingNotes(value, base.current);
      base.current = notes;
      if (notes !== value && pending.current === null) setText(notes);
      setState("saved");
    } catch {
      pending.current ??= value;
      setState("error");
    }
  }, []);

  const shown = recording && !!open;
  useEffect(() => {
    if (!shown) return;
    field.current?.focus();
    let live = true;
    api.recordingNotes()
      .then(({ notes }) => {
        if (!live || pending.current !== null) return;
        base.current = notes;
        setText(notes);
      })
      .catch(() => {});
    return () => {
      live = false;
      clearTimeout(timer.current);
      void save();
    };
  }, [shown, save]);

  // Stopped with something not saved yet: it goes to the saved meeting.
  useEffect(() => {
    if (!recording) return;
    return () => {
      clearTimeout(timer.current);
      const value = pending.current;
      pending.current = null;
      base.current = "";
      setText("");
      setState("idle");
      if (value !== null && session.current) {
        api.patchSession(session.current, { notes: value }).catch(() => {});
      }
    };
  }, [recording]);

  const change = (value: string) => {
    setText(value);
    pending.current = value;
    setState("idle");
    clearTimeout(timer.current);
    timer.current = setTimeout(save, SAVE_AFTER_MS);
  };

  const stamp = () => {
    const area = box.current?.querySelector("textarea");
    const out = insertStamp(text, area?.selectionStart ?? text.length, elapsedS);
    change(out.text);
    requestAnimationFrame(() => {
      area?.focus();
      area?.setSelectionRange(out.caret, out.caret);
    });
  };

  if (!shown) return null;
  return (
    <SidePanel title="Call notes" request={open} onClose={onClose}>
      <SpaceBetween size="s">
        <Box color="text-body-secondary">
          Saved to this meeting&apos;s Notes as you type. The summary reads them.
        </Box>
        <div ref={box}>
          <Textarea
            ref={field}
            ariaLabel="Call notes"
            rows={18}
            value={text}
            onChange={({ detail }) => change(detail.value)}
            placeholder="What the transcript won't have: context, decisions, who does what."
          />
        </div>
        <SpaceBetween direction="horizontal" size="s" alignItems="center">
          <Button iconName="history" onClick={stamp}>Insert time</Button>
          <span aria-live="polite">
            {state === "saving" && <Status type="loading">Saving</Status>}
            {state === "saved" && <Status type="success">Saved</Status>}
            {state === "error" && (
              <Status type="error">Not saved yet. It is tried again when you type.</Status>
            )}
          </span>
        </SpaceBetween>
      </SpaceBetween>
    </SidePanel>
  );
}
