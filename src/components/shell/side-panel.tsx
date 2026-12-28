"use client";

/**
 * The panel beside the page, for the details of a row.
 *
 * The frame owns the panel and views fill it: <SidePanel> anywhere inside
 * `connect` opens it, and taking that out closes it. When more than one
 * is there the last to open shows, and closing it goes back to the one
 * before. The contents are drawn through a portal, so they stay part of
 * the component that brought them.
 *
 * The keyboard goes into a panel when it opens, Escape closes it, and
 * then the keyboard is back where it was.
 */

import {
  createContext, useCallback, useContext, useEffect, useId, useMemo, useRef,
  useState, type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import SplitPanel from "@cloudscape-design/components/split-panel";

interface Panel {
  id: string;
  title: string;
  close: () => void;
}

interface PanelHost {
  /** Where the contents go, for the panel on top. */
  host: HTMLElement | null;
  top: string | null;
  /** Open it, or bring it to the front when it is there already. */
  open: (id: string, close: () => void) => void;
  name: (id: string, title: string) => void;
  close: (id: string) => void;
}

const Host = createContext<PanelHost>({
  host: null, top: null, open: () => {}, name: () => {}, close: () => {},
});

const SIZE_KEY = "mr-side-panel";
const DEFAULT_SIZE = 480;

function savedSize(): number {
  try {
    const n = Number(localStorage.getItem(SIZE_KEY));
    return n >= 280 && n <= 2000 ? n : DEFAULT_SIZE;
  } catch {
    return DEFAULT_SIZE;
  }
}

/** For the frame: the layout's panel props, and what views connect to. */
export function useSidePanelFrame() {
  const [panels, setPanels] = useState<Panel[]>([]);
  const [host, setHost] = useState<HTMLElement | null>(null);
  const [size, setSize] = useState(DEFAULT_SIZE);
  useEffect(() => { void Promise.resolve().then(() => setSize(savedSize())); }, []);

  const open = useCallback((id: string, close: () => void) => {
    setPanels((all) => [
      ...all.filter((p) => p.id !== id),
      { id, close, title: all.find((p) => p.id === id)?.title ?? "" },
    ]);
  }, []);
  const name = useCallback((id: string, title: string) => {
    setPanels((all) => all.map((p) => (p.id === id && p.title !== title ? { ...p, title } : p)));
  }, []);
  const close = useCallback((id: string) => {
    setPanels((all) => all.filter((p) => p.id !== id));
  }, []);
  const panel = panels.at(-1) ?? null;
  const top = panel?.id ?? null;
  const value = useMemo(() => ({ host, top, open, name, close }), [host, top, open, name, close]);

  return {
    connect: (children: ReactNode) => <Host.Provider value={value}>{children}</Host.Provider>,
    layout: {
      splitPanel: panel ? (
        <SplitPanel header={panel.title} hidePreferencesButton closeBehavior="hide">
          <div ref={setHost} />
        </SplitPanel>
      ) : undefined,
      splitPanelOpen: !!panel,
      splitPanelPreferences: { position: "side" as const },
      splitPanelSize: size,
      onSplitPanelToggle: ({ detail }: { detail: { open: boolean } }) => {
        if (!detail.open) panel?.close();
      },
      onSplitPanelResize: ({ detail }: { detail: { size: number } }) => {
        setSize(detail.size);
        try { localStorage.setItem(SIZE_KEY, String(Math.round(detail.size))); }
        catch { /* storage unavailable */ }
      },
    },
  };
}

export function SidePanel({ title, request, onClose, children }: {
  title: string;
  /** What was asked for. A new one brings the panel to the front, and a
   *  new title does not: that can come from a refresh in the background. */
  request: unknown;
  onClose: () => void;
  children: ReactNode;
}) {
  const id = useId();
  const { host, top, open, name, close } = useContext(Host);
  const onCloseNow = useRef(onClose);
  useEffect(() => { onCloseNow.current = onClose; });
  const body = useRef<HTMLDivElement>(null);
  const openedFrom = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const from = document.activeElement;
    if (from instanceof HTMLElement && from !== document.body && !body.current?.contains(from)) {
      openedFrom.current = from;
    }
    open(id, () => onCloseNow.current());
  }, [open, id, request]);
  useEffect(() => name(id, title), [name, id, title]);
  useEffect(() => () => {
    close(id);
    // Not when the keyboard is somewhere else by now: another row, or a
    // field on the page.
    const at = document.activeElement;
    if (!at || at === document.body || at.closest(`[data-panel="${CSS.escape(id)}"]`)) {
      openedFrom.current?.focus({ preventScroll: true });
    }
  }, [close, id]);
  const shown = !!host && top === id;
  useEffect(() => {
    // Unless something in it took the keyboard already.
    if (shown && !body.current?.contains(document.activeElement)) {
      body.current?.focus({ preventScroll: true });
    }
  }, [shown, request]);
  if (!shown) return null;
  return createPortal(
    <div
      ref={body}
      className="panel-body"
      data-panel={id}
      role="group"
      aria-label={title}
      tabIndex={-1}
      onKeyDown={(e) => {
        // An open list or window inside takes its own Escape first. What a
        // window sends up is not from in here, only from a part of it.
        if (e.key === "Escape" && !e.defaultPrevented && e.currentTarget.contains(e.target as Node)) {
          onClose();
        }
      }}
    >
      {children}
    </div>, host);
}
