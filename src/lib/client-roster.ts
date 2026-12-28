/** The clients there are, and what is filed under each. */

import type { DocumentSkip, SessionSummary } from "@/lib/api";
import { normalizeName } from "@/lib/client-admin";

type Meeting = Pick<SessionSummary, "client" | "project" | "duration_s" | "started_at">;

export interface ClientRow {
  name: string;
  meetings: number;
  projects: number;
  seconds: number;
  /** When its latest meeting was, "" for none. */
  latest: string;
}

/**
 * One row for each client, from its meetings and from what is set up:
 * a client without meetings is only known by its settings.
 *
 * Names are the same when only capitals or spaces around them differ, as
 * in the backend. Of two spellings the one that is not all capitals shows.
 */
export function clientRows(meetings: readonly Meeting[], setUp: readonly string[]): ClientRow[] {
  const rows = new Map<string, ClientRow & { of: Set<string> }>();
  const row = (raw: string) => {
    const key = normalizeName(raw);
    if (!key) return null;
    const name = raw.trim();
    let r = rows.get(key);
    if (!r) {
      r = { name, meetings: 0, projects: 0, seconds: 0, latest: "", of: new Set() };
      rows.set(key, r);
    } else if (r.name === r.name.toUpperCase() && name !== name.toUpperCase()) {
      r.name = name;
    }
    return r;
  };
  for (const m of meetings) {
    const r = row(m.client);
    if (!r) continue;
    r.meetings += 1;
    r.seconds += m.duration_s;
    if ((m.started_at || "") > r.latest) r.latest = m.started_at;
    if (m.project) r.of.add(m.project);
  }
  // Last: what a meeting is filed under wins over how it was set up.
  for (const name of setUp) row(name);
  return [...rows.values()]
    .map(({ of, ...r }) => ({ ...r, projects: of.size }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export function meetingsOf<T extends Pick<Meeting, "client">>(client: string, meetings: readonly T[]): T[] {
  const key = normalizeName(client);
  return meetings.filter((m) => normalizeName(m.client) === key);
}

export interface SkipGroup {
  reason: string;
  expected: boolean;
  files: string[];
}

/** Files that were left out for the same reason, the most first. */
export function skipGroups(skipped: readonly DocumentSkip[]): SkipGroup[] {
  const groups = new Map<string, SkipGroup>();
  for (const { reason, expected, file } of skipped) {
    const g = groups.get(reason);
    if (g) g.files.push(file);
    else groups.set(reason, { reason, expected, files: [file] });
  }
  return [...groups.values()].sort((a, b) => b.files.length - a.files.length);
}
