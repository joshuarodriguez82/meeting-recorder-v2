import { useEffect, useMemo, useState } from "react";
import { api, type FollowUpStatusEntry, type ItemStatusDoc, type SessionSummary } from "@/lib/api";
import { readFollowUps, withSaved, type FollowUp } from "@/lib/follow-ups";
import { toast } from "@/lib/notify";

/** Every action item of these meetings, null while they are read, and
 *  how to tick one. */
export function useFollowUps(sessions: readonly SessionSummary[]) {
  const [found, setFound] = useState<FollowUp[] | null>(null);
  const [saved, setSaved] = useState<Record<string, ItemStatusDoc>>({});

  useEffect(() => {
    let gone = false;
    api.listAllItemStatus()
      .then((r) => { if (!gone) setSaved(r.sessions || {}); })
      .catch(() => { /* what the notes say still shows */ });
    return () => { gone = true; };
  }, []);
  useEffect(() => {
    let gone = false;
    void readFollowUps(sessions).then((f) => { if (!gone) setFound(f); });
    return () => { gone = true; };
  }, [sessions]);

  const items = useMemo(() => found && withSaved(found, saved), [found, saved]);

  const setDone = async ({ sessionId, itemHash }: FollowUp, done: boolean) => {
    const before = saved[sessionId]?.follow_ups?.[itemHash];
    const put = (entry: FollowUpStatusEntry | undefined) => setSaved((prev) => {
      const doc = prev[sessionId] ?? { follow_ups: {}, decisions: {} };
      const entries = { ...doc.follow_ups };
      if (entry) entries[itemHash] = entry;
      else delete entries[itemHash];
      return { ...prev, [sessionId]: { ...doc, follow_ups: entries } };
    });
    put({ done, updated_at: new Date().toISOString() });
    try {
      await api.setFollowUpDone(sessionId, itemHash, done);
    } catch (e) {
      put(before);
      toast.error("It was not saved", { description: e instanceof Error ? e.message : String(e) });
    }
  };
  return { items, setDone };
}
