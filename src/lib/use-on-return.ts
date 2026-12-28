import { useEffect, useRef } from "react";

/** Runs `again` when the window is looked at again, for what may have
 *  changed meanwhile. At most every ten seconds: coming back can count
 *  twice. */
export function useOnReturn(again: () => void) {
  const now = useRef(again);
  useEffect(() => { now.current = again; });
  useEffect(() => {
    let last = 0;
    const back = () => {
      if (document.visibilityState !== "visible" || Date.now() - last < 10_000) return;
      last = Date.now();
      now.current();
    };
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", back);
    return () => {
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);
}
