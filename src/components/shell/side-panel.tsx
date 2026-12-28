"use client";

/**
 * The panel beside the page, for the details of a row.
 *
 * The frame owns the panel and views fill it: <SidePanel> anywhere inside
 * `connect` opens it, and taking that out closes it. When more than one
 * is there the last to open shows, and closing it goes back to the one
 * before. The contents are drawn through a portal, so they stay part of
 * the component that brought them.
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
  open: (panel: Panel) => void;
  close: (id: string) => void;
}

const Host = createContext<PanelHost>({
  host: null, top: null, open: () => {}, close: () => {},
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

  const open = useCallback((panel: Panel) => {
    // Also when it is there already: another row was opened in it.
    setPanels((all) => [...all.filter((p) => p.id !== panel.id), panel]);
  }, []);
  const close = useCallback((id: string) => {
    setPanels((all) => all.filter((p) => p.id !== id));
  }, []);
  const panel = panels.at(-1) ?? null;
  const top = panel?.id ?? null;
  const value = useMemo(() => ({ host, top, open, close }), [host, top, open, close]);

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

export function SidePanel({ title, onClose, children }: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const id = useId();
  const { host, top, open, close } = useContext(Host);
  const onCloseNow = useRef(onClose);
  useEffect(() => { onCloseNow.current = onClose; });
  useEffect(() => {
    open({ id, title, close: () => onCloseNow.current() });
  }, [open, id, title]);
  useEffect(() => () => close(id), [close, id]);
  return host && top === id ? createPortal(children, host) : null;
}
