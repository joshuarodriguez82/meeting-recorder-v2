import type { SessionSummary } from "./api";
import { isUnattributed } from "./speakers";

/** Whether a speaker still has the label the diarizer gave.
 *  The rule of is_unnamed in backend/core/speaker_roster.py. */
export function isUnnamed(name: string | null | undefined): boolean {
  const n = (name ?? "").trim();
  return !n || /^SPEAKER(_\w+|[ _]?\d+)$/i.test(n);
}

/** How many people in a session's speaker map have no name yet. */
export function countUnnamed(
  speakers: Record<string, string | { display_name?: string }> | null | undefined,
): number {
  return Object.entries(speakers ?? {}).filter(([id, s]) =>
    !isUnattributed(id)
    && isUnnamed(typeof s === "string" ? s : s.display_name)).length;
}

export interface HubMeetings {
  /** Processed, but without a client, so never sent. Newest first. */
  noClient: SessionSummary[];
  /** Sent (or about to be) with speakers who have no name. */
  unnamed: { session: SessionSummary; count: number }[];
}

/** The processed meetings that need something before the hub has them
 *  complete. */
export function hubMeetingsToFix(sessions: SessionSummary[]): HubMeetings {
  const ready = sessions.filter((s) => s.has_summary);
  return {
    noClient: ready.filter((s) => !s.client?.trim()),
    unnamed: ready
      .filter((s) => s.client?.trim())
      .map((session) => ({ session, count: countUnnamed(session.speakers) }))
      .filter((m) => m.count > 0),
  };
}
