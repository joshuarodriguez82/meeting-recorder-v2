import { useEffect, useRef, useState } from "react";
import { api, type SemanticSearchResult } from "@/lib/api";

export interface Answer {
  id: number;
  question: string;
  sources: SemanticSearchResult[];
  text: string;
  state: "streaming" | "done";
  error?: string;
}

/** The backend's own words from what it sent, which can be JSON. */
function reasonIn(message: string): string {
  try {
    const { detail } = JSON.parse(message) as { detail?: unknown };
    return typeof detail === "string" && detail ? detail : message;
  } catch {
    return message;
  }
}

/**
 * What was asked, the newest first. Every answer is a paid AI call, so
 * `ask` runs from a press and never from an effect.
 */
export function useAnswers() {
  const [answers, setAnswers] = useState<Answer[]>([]);
  const request = useRef<{ abort: () => void } | null>(null);
  const next = useRef(0);
  // Not into nothing when the page is left: it is paid for.
  useEffect(() => () => request.current?.abort(), []);
  const streaming = answers[0]?.state === "streaming";

  const ask = (question: string, client: string, project: string) => {
    if (!question || streaming) return;
    next.current += 1;
    const id = next.current;
    setAnswers((all) => [{ id, question, sources: [], text: "", state: "streaming" }, ...all]);
    const put = (some: (a: Answer) => Partial<Answer>) =>
      setAnswers((all) => all.map((a) => (a.id === id ? { ...a, ...some(a) } : a)));
    request.current = api.qaStream(
      { query: question, top_k: 8, client: client || undefined, project: project || undefined },
      {
        onSources: (sources) => put(() => ({ sources })),
        onText: (t) => put((a) => ({ text: a.text + t })),
        onDone: () => put(() => ({ state: "done" })),
        onError: (m) => put(() => ({ state: "done", error: reasonIn(m) })),
      });
  };
  const stop = () => {
    request.current?.abort();
    setAnswers((all) => all.map((a) => ({ ...a, state: "done" })));
  };
  return { answers, streaming, ask, stop, clear: () => setAnswers([]) };
}
