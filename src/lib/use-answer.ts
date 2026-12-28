import { useEffect, useRef, useState } from "react";

/** The answer to what was asked last. A new `asked` object asks again,
 *  with the same words too, and an answer that comes late is dropped. */
export function useAnswer<Q extends object, A>(asked: Q | null, ask: (q: Q) => Promise<A>) {
  const [got, setGot] = useState<{ to: Q; answer?: A; error?: string } | null>(null);
  const how = useRef(ask);
  useEffect(() => { how.current = ask; });
  useEffect(() => {
    if (!asked) return;
    let gone = false;
    how.current(asked)
      .then((answer) => { if (!gone) setGot({ to: asked, answer }); })
      .catch((e) => { if (!gone) setGot({ to: asked, error: e instanceof Error ? e.message : String(e) }); });
    return () => { gone = true; };
  }, [asked]);
  const here = got && got.to === asked ? got : null;
  return {
    answer: here?.answer,
    error: here?.error,
    loading: !!asked && !here,
    /** Changes the answer, unless something else was asked since. */
    change: (to: (a: A) => A) => setGot((g) =>
      (g && g.to === asked && g.answer !== undefined ? { ...g, answer: to(g.answer) } : g)),
  };
}
