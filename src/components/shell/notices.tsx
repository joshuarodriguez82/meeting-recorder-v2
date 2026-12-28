"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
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
    // Never "alert": Flashbar moves the keyboard to one of those, out of
    // whatever is being typed. "status" is read out without that.
    ariaRole: "status",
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

/**
 * The messages raised through lib/notify.
 *
 * A layer of its own, not the layout's message area: a message has to be
 * readable while a dialog is open, and one that comes and goes must not
 * push the page down and up again under someone's hand.
 */
export function Notices() {
  const notices = useSyncExternalStore(toast.subscribe, toast.current, () => NONE);
  const layer = useRef<HTMLDivElement>(null);
  // A message that goes from under the pointer, or with the keyboard on
  // it, sends no leave or blur, and the rest would be held for good.
  useEffect(() => {
    const el = layer.current;
    if (el && !el.matches(":hover") && !el.contains(document.activeElement)) toast.resume();
  }, [notices]);
  return (
    <div
      ref={layer}
      className="notices"
      role="region"
      aria-label="Messages"
      onMouseEnter={toast.pause}
      onMouseLeave={toast.resume}
      onFocus={toast.pause}
      onBlur={toast.resume}
    >
      <Flashbar items={notices.map(toFlash)} />
    </div>
  );
}
