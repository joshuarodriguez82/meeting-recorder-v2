import { useEffect, useState } from "react";

/** 65 → "1:05", 3725 → "1:02:05". */
export function clock(seconds: number): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

/** Whole seconds since `startedAt`, ticking; 0 when there is no start. */
export function useElapsed(startedAt: string | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!startedAt) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [startedAt]);
  const start = startedAt ? Date.parse(startedAt) : NaN;
  return Number.isNaN(start) ? 0 : Math.max(0, Math.floor((now - start) / 1000));
}
