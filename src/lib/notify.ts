/**
 * Messages to the person using the app ("Recording stopped", "Couldn't
 * save"), raised from anywhere and shown by components/shell/notices.
 *
 * A plain store with its own timers, so when a message appears, is
 * replaced and goes away can be tested without a page.
 */

import type { ReactNode } from "react";

export type NoticeKind = "success" | "error" | "warning" | "info" | "loading";

export interface NoticeButton {
  label: string;
  onClick: () => void;
}

export interface NoticeOptions {
  /** Raising a message with the id of one on screen takes its place. */
  id?: string;
  description?: ReactNode;
  /** Milliseconds on screen. Infinity: until dismissed or replaced. */
  duration?: number;
  action?: NoticeButton;
  /** A second way out, for when closing it means something. */
  cancel?: NoticeButton;
}

export interface Notice extends NoticeOptions {
  id: string;
  kind: NoticeKind;
  message: ReactNode;
  duration: number;
}

const DURATION: Record<NoticeKind, number> = {
  success: 5_000,
  info: 5_000,
  // Long enough to read a sentence about what went wrong.
  warning: 10_000,
  error: 10_000,
  loading: Infinity,
};

/** On screen at once. More than this and nobody reads any of them. */
const MAX_NOTICES = 6;

export function createNotifier() {
  let notices: readonly Notice[] = [];
  let nextId = 1;
  let paused = false;
  const listeners = new Set<() => void>();
  const timers = new Map<string, ReturnType<typeof setTimeout>>();

  const stopTimer = (id: string) => {
    clearTimeout(timers.get(id));
    timers.delete(id);
  };

  const publish = (next: readonly Notice[]) => {
    notices = next;
    for (const listener of listeners) listener();
  };

  const dismiss = (id?: string) => {
    if (id === undefined) {
      for (const n of notices) stopTimer(n.id);
      publish([]);
      return;
    }
    stopTimer(id);
    if (notices.some((n) => n.id === id)) publish(notices.filter((n) => n.id !== id));
  };

  const startTimer = (n: Notice) => {
    stopTimer(n.id);
    if (paused || !Number.isFinite(n.duration)) return;
    timers.set(n.id, setTimeout(() => dismiss(n.id), n.duration));
  };

  const show = (kind: NoticeKind, message: ReactNode, options: NoticeOptions = {}): string => {
    // The same words again are the same message, not a second one.
    const same = options.id === undefined && typeof message === "string"
      ? notices.find((n) => n.kind === kind && n.message === message
        && n.description === options.description)
      : undefined;
    const notice: Notice = {
      ...options,
      id: options.id ?? same?.id ?? `n${nextId++}`,
      kind,
      message,
      duration: options.duration ?? DURATION[kind],
    };
    const known = notices.some((n) => n.id === notice.id);
    let next = known
      ? notices.map((n) => (n.id === notice.id ? notice : n))
      : [notice, ...notices];
    // Make room by dropping the oldest that was going to leave anyway:
    // one that waits to be dismissed is waiting for a reason.
    while (next.length > MAX_NOTICES) {
      const leaving = next.findLastIndex((n) => Number.isFinite(n.duration));
      if (leaving <= 0) break;
      stopTimer(next[leaving].id);
      next = next.filter((_, i) => i !== leaving);
    }
    publish(next);
    startTimer(notice);
    return notice.id;
  };

  const raise = (kind: NoticeKind) =>
    (message: ReactNode, options?: NoticeOptions) => show(kind, message, options);

  return Object.assign(raise("info"), {
    success: raise("success"),
    error: raise("error"),
    warning: raise("warning"),
    info: raise("info"),
    message: raise("info"),
    loading: raise("loading"),
    dismiss,
    /** Hold the messages while someone is reading or reaching for one. */
    pause() {
      paused = true;
      for (const n of notices) stopTimer(n.id);
    },
    resume() {
      if (!paused) return;
      paused = false;
      for (const n of notices) startTimer(n);
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    current: () => notices,
  });
}

export const toast = createNotifier();
