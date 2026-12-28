import { useEffect, useMemo, useRef, useState } from "react";
import { api, type SessionFull, type SessionSummary } from "@/lib/api";

/** The transcripts of `wanted`, each read once. null is one that could
 *  not be read. */
export function useTranscripts(wanted: readonly SessionSummary[]) {
  const [texts, setTexts] = useState<Record<string, string | null>>({});
  const asked = useRef(new Set<string>());
  // A list made anew with the same meetings is not another one.
  const ids = wanted.map((m) => m.session_id).join("\n");
  useEffect(() => {
    const missing = ids.split("\n").filter((id) => id && !asked.current.has(id));
    if (!missing.length) return;
    for (const id of missing) asked.current.add(id);
    void Promise.all(missing.map(async (id) => {
      try {
        const { segments } = (await api.getSessionRaw(id)) as unknown as SessionFull;
        return [id, (segments ?? []).map((s) => s.text).join(" ")] as const;
      } catch {
        return [id, null] as const;
      }
    })).then((read) => setTexts((all) => ({ ...all, ...Object.fromEntries(read) })));
  }, [ids]);
  const reading = useMemo(() => ids.split("\n").some((id) => id && !(id in texts)), [ids, texts]);
  return { texts, reading };
}
