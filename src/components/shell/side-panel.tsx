"use client";

/**
 * The panel beside the page, for the details of a row.
 *
 * The frame owns the panel and a view fills it: <SidePanel> anywhere in a
 * view opens it, and taking that out closes it. The contents are drawn
 * through a portal, so they stay part of the view and keep its state.
 */

import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import SplitPanel from "@cloudscape-design/components/split-panel";

interface Panel {
  title: string;
  close: () => void;
}

interface PanelHost {
  host: HTMLElement | null;
  /** Opens the panel; the result takes it away again. */
  show: (panel: Panel) => () => void;
}

const Host = createContext<PanelHost>({ host: null, show: () => () => {} });

const SIZE_KEY = "mr-side-panel";
const DEFAULT_SIZE = 420;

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
  const [panel, setPanel] = useState<Panel | null>(null);
  const [host, setHost] = useState<HTMLElement | null>(null);
  const [size, setSize] = useState(DEFAULT_SIZE);
  useEffect(() => { void Promise.resolve().then(() => setSize(savedSize())); }, []);

  const show = useCallback((next: Panel) => {
    setPanel(next);
    // Only its own: by then another may have taken the place.
    return () => setPanel((now) => (now === next ? null : now));
  }, []);
  const value = useMemo(() => ({ host, show }), [host, show]);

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
  const { host, show } = useContext(Host);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  useEffect(() => show({ title, close: () => close.current() }), [show, title]);
  return host ? createPortal(children, host) : null;
}
