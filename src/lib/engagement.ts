/** Reading an engagement register: the names to pick from, and how what
 *  is in it is said. */

import type { EngagementRecord, SessionSummary } from "@/lib/api";

/** One of each, whatever the capitals, as the register counts them. */
function names(all: readonly string[]): string[] {
  const found = new Map<string, string>();
  for (const n of all) if (n && !found.has(n.toLowerCase())) found.set(n.toLowerCase(), n);
  return [...found.values()].sort((a, b) => a.localeCompare(b));
}
export const clientsOf = (sessions: readonly SessionSummary[]) => names(sessions.map((s) => s.client));
/** The projects of one client, or with "" of everyone. */
export const projectsOf = (sessions: readonly SessionSummary[], client: string) =>
  names(sessions.filter((s) => !client || s.client.toLowerCase() === client.toLowerCase()).map((s) => s.project));

/** "at-risk" as "At risk", "in_progress" as "In progress". */
export function said(value: unknown): string {
  const words = String(value ?? "").replace(/[-_]/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const OVER = new Set(["met", "dropped", "done", "answered", "closed", "rejected"]);
export const isOver = (r: EngagementRecord) => OVER.has(r.status);

export const lastRaised = (r: EngagementRecord) =>
  r.occurrences.reduce((last, o) => (o.at > last ? o.at : last), "");
