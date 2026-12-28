"use client";

import { useSyncExternalStore } from "react";
import Button from "@cloudscape-design/components/button";
import Flashbar, { type FlashbarProps } from "@cloudscape-design/components/flashbar";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { toast, type Notice } from "@/lib/notify";

const NONE: readonly Notice[] = [];

function toFlash(n: Notice): FlashbarProps.MessageDefinition {
  const close = () => toast.dismiss(n.id);
  const press = (run: () => void) => () => { close(); run(); };
  return {
    id: n.id,
    type: n.kind === "loading" ? "in-progress" : n.kind,
    loading: n.kind === "loading",
    // An error interrupts a screen reader; the rest wait their turn.
    ariaRole: n.kind === "error" ? "alert" : "status",
    header: n.description ? n.message : undefined,
    content: n.description ?? n.message,
    action: n.action || n.cancel ? (
      <SpaceBetween direction="horizontal" size="xs">
        {n.cancel && (
          <Button onClick={press(n.cancel.onClick)}>{n.cancel.label}</Button>
        )}
        {n.action && (
          <Button onClick={press(n.action.onClick)}>{n.action.label}</Button>
        )}
      </SpaceBetween>
    ) : undefined,
    dismissible: true,
    dismissLabel: "Dismiss",
    onDismiss: close,
  };
}

/** The messages raised through lib/notify. */
export function Notices() {
  const notices = useSyncExternalStore(toast.subscribe, toast.current, () => NONE);
  return (
    <div
      onMouseEnter={toast.pause}
      onMouseLeave={toast.resume}
      onFocus={toast.pause}
      onBlur={toast.resume}
    >
      <Flashbar items={notices.map(toFlash)} />
    </div>
  );
}
