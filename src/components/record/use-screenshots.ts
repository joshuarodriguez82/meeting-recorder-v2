"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { toast } from "@/lib/notify";

/** A display, in the physical pixels the capture command wants. */
export interface Screen {
  name: string | null;
  x: number;
  y: number;
  width: number;
  height: number;
  scale: number;
}

export interface Shot {
  /** Its place in the meeting's list, which its address needs. */
  index: number;
  takenAt: number;
}

/** The displays. None outside the desktop app. */
async function screens(): Promise<Screen[]> {
  try {
    const { availableMonitors } = await import("@tauri-apps/api/window");
    return (await availableMonitors()).map((m) => ({
      name: m.name ?? null,
      x: m.position.x,
      y: m.position.y,
      width: m.size.width,
      height: m.size.height,
      scale: m.scaleFactor,
    }));
  } catch {
    return [];
  }
}

/** Takes pictures of the screen and adds them to the recording. */
export function useScreenshots(recording: boolean) {
  const [busy, setBusy] = useState(false);
  const [shots, setShots] = useState<Shot[]>([]);
  const [folder, setFolder] = useState<string | null>(null);
  // With more than one display, which one is asked.
  const [choice, setChoice] = useState<{ dir: string; screens: Screen[] } | null>(null);

  // Known before the first one is taken: "where do they go" is the
  // question people have. The endpoint only answers during a recording.
  useEffect(() => {
    if (!recording) return;
    let live = true;
    api.getScreenshotDir()
      .then((r) => { if (live) setFolder(r.dir); })
      .catch(() => {});
    return () => {
      live = false;
      setShots([]);
      setChoice(null);
    };
  }, [recording]);

  // The desktop shell takes it: macOS gives the permission to the app,
  // not to the backend it starts.
  const capture = useCallback(async (dir: string, s: Screen | undefined) => {
    setBusy(true);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const path = await invoke<string>("capture_screenshot", {
        dir,
        x: Math.round(s?.x ?? 0),
        y: Math.round(s?.y ?? 0),
        width: Math.round(s?.width ?? 0),
        height: Math.round(s?.height ?? 0),
        scale: s?.scale ?? 1,
      });
      const { count } = await api.attachScreenshot(path);
      setShots((all) => [...all, { index: count - 1, takenAt: Date.now() }]);
      toast.success("Screenshot added", {
        description: `${count} so far. The AI sees them when it writes the summary.`,
      });
    } catch (e) {
      toast.error(`Screenshot failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  }, []);

  const take = async () => {
    setBusy(true);
    try {
      const { dir } = await api.getScreenshotDir();
      const found = await screens();
      if (found.length <= 1) await capture(dir, found[0]);
      else setChoice({ dir, screens: found });
    } catch (e) {
      toast.error(`Screenshot failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  // By itself every so many minutes, when Settings says so. Always the
  // first display: nobody is there to choose.
  useEffect(() => {
    if (!recording) return;
    let live = true;
    let timer: ReturnType<typeof setInterval> | undefined;
    void (async () => {
      const settings = await api.getSettings().catch(() => null);
      const minutes = Math.min(60, settings?.auto_screenshot_interval_minutes || 0);
      if (!live || minutes <= 0) return;
      timer = setInterval(async () => {
        try {
          const { dir } = await api.getScreenshotDir();
          const [first] = await screens();
          if (live) await capture(dir, first);
        } catch {
          // Not worth a message every few minutes. The button says why.
        }
      }, minutes * 60_000);
    })();
    return () => { live = false; clearInterval(timer); };
  }, [recording, capture]);

  return {
    busy, shots, folder, choice, take,
    choose: (s: Screen) => {
      if (choice) void capture(choice.dir, s);
      setChoice(null);
    },
    dismissChoice: () => setChoice(null),
  };
}

export type Screenshots = ReturnType<typeof useScreenshots>;
