import { useEffect, useRef, useState } from "react";

/** Loads something once, when the card is first shown. `again` asks for
 *  it anew. A reply that comes after the card is gone is dropped. */
export function useLoaded<T>(load: () => Promise<T>) {
  const [state, setState] = useState<{ data: T | null; error: unknown; loading: boolean }>(
    { data: null, error: null, loading: true });
  const how = useRef(load);
  const gone = useRef(false);
  const ask = useRef(async () => {
    try {
      const data = await how.current();
      if (!gone.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (!gone.current) setState((s) => ({ ...s, error, loading: false }));
    }
  });
  useEffect(() => { how.current = load; });
  useEffect(() => {
    gone.current = false;
    void ask.current();
    return () => { gone.current = true; };
  }, []);
  return {
    ...state,
    set: (data: T) => setState({ data, error: null, loading: false }),
    again: () => {
      setState((s) => ({ ...s, loading: true }));
      return ask.current();
    },
  };
}
