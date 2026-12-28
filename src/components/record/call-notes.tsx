"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea, { type TextareaProps } from "@cloudscape-design/components/textarea";
import { api, ApiError } from "@/lib/api";
import { insertStamp } from "@/lib/insert-stamp";
import { toast } from "@/lib/notify";
import { Status } from "@/components/common/status";
import { SidePanel } from "@/components/shell/side-panel";

const SAVE_AFTER_MS = 600;

/**
 * Notes during the call: the same Notes the meeting has afterwards. The
 * summary and the Co-Pilot read them.
 *
 * They go to the recording in progress and not to its file, because
 * stopping writes the recording over that file. One of these is for one
 * recording, and is there for as long as it runs, open or not. The
 * backend is asked by its id: a recording is over there before this
 * screen hears of it, and another one can have begun.
 */
export function CallNotes({ sessionId, open, onClose, elapsedS }: {
  sessionId: string;
  /** A new object each time they are asked for. */
  open: object | null;
  onClose: () => void;
  elapsedS: number;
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

  const save = useCallback(async () => {
    const value = pending.current;
    if (value === null) return;
    pending.current = null;
    setState("saving");
    try {
      const { notes } = await api.saveRecordingNotes(value, base.current, sessionId)
        .catch(async (e) => {
          // Over: it goes to the saved meeting.
          if (!(e instanceof ApiError && e.status === 409)) throw e;
          await api.patchSession(sessionId, { notes: value });
          return { notes: value };
        });
      base.current = notes;
      if (notes !== value && pending.current === null) setText(notes);
      setState("saved");
    } catch (e) {
      pending.current ??= value;
      setState("error");
      throw e;
    }
  }, [sessionId]);
  const trySave = useCallback(() => { save().catch(() => { /* said by "error" */ }); }, [save]);

  // What is not saved yet when the recording ends, or this screen closes.
  useEffect(() => () => {
    clearTimeout(timer.current);
    save().catch((e) => toast.error("The last call notes were not saved", {
      description: e instanceof Error ? e.message : String(e),
    }));
  }, [save]);

  const shown = !!open;
  useEffect(() => {
    if (!shown) return;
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
      trySave();
    };
  }, [shown, trySave]);
  // Asked for again while they are open.
  useEffect(() => { if (open) field.current?.focus(); }, [open]);

  const change = (value: string) => {
    setText(value);
    pending.current = value;
    setState("idle");
    clearTimeout(timer.current);
    timer.current = setTimeout(trySave, SAVE_AFTER_MS);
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
            autoFocus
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
