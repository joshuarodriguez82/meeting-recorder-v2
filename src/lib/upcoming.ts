/** What the app knows and may do about a meeting in the calendar. */

import type { Meeting } from "./api";

/** Tells meetings apart. A "Sync" can come twice a day. */
export const meetingKey = (m: Pick<Meeting, "subject" | "start">) => `${m.subject}|${m.start}`;

export const isOver = (m: Pick<Meeting, "end">) => Date.parse(m.end) < Date.now();

/**
 * Starts at midnight and runs whole days: a birthday, a holiday, a trip.
 * Auto-record never starts one, whichever calendar it came from. The same
 * rule as `_is_all_day` in backend/services/auto_record_service.py.
 */
export function isAllDay(m: Pick<Meeting, "start" | "end">): boolean {
  const start = new Date(m.start);
  const end = new Date(m.end);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return false;
  if (start.getHours() || start.getMinutes()) return false;
  const seconds = (end.getTime() - start.getTime()) / 1000;
  return seconds >= 23 * 3600 && seconds % (24 * 3600) < 60;
}

const PREFIX = /^\s*(?:re|fw|fwd|updated!?|canceled|cancelled|accepted|declined|tentative)\s*[:!]\s*/i;

/**
 * The subject without what Outlook puts in front of it: a changed invite
 * comes back as "Updated! Weekly Sync". The same as `normalize_subject` in
 * backend/services/extension_calendar_service.py, which auto-record uses.
 */
export function canonicalSubject(subject: string): string {
  let s = subject || "";
  while (PREFIX.test(s)) s = s.replace(PREFIX, "");
  return s.replace(/\s+/g, " ").trim().toLowerCase();
}

export interface Blocklist {
  subjects: string[];
  patterns: string[];
}

/**
 * Why auto-record leaves a meeting alone, or null when it does not. A
 * subject the user turned off comes first: that one can be turned on
 * again from the list, and a pattern only in Settings.
 */
export function autoRecordBlock(
  m: Pick<Meeting, "subject" | "start" | "end">, list: Blocklist,
): { why: "all-day" | "subject" } | { why: "pattern"; pattern: string } | null {
  if (isAllDay(m)) return { why: "all-day" };
  const raw = (m.subject || "").trim().toLowerCase();
  const canonical = canonicalSubject(m.subject);
  if (list.subjects.some((s) => s.trim().toLowerCase() === raw
    || (!!canonical && canonicalSubject(s) === canonical))) return { why: "subject" };
  const pattern = list.patterns.find((p) => p.trim()
    && (m.subject || "").toLowerCase().includes(p.trim().toLowerCase()));
  return pattern ? { why: "pattern", pattern } : null;
}

/** "Today", "Tomorrow", or the day of the week. */
export function dayName(at: Date, now = new Date(), locale?: string): string {
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(at) - midnight(now)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  return at.toLocaleDateString(locale, { weekday: "short" });
}

/** "12 min ago", or null for no time at all. */
export function timeAgo(iso: string | null | undefined, now = Date.now()): string | null {
  const at = Date.parse(iso ?? "");
  if (Number.isNaN(at)) return null;
  const minutes = Math.max(0, Math.round((now - at) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m ago`;
}

/** Why there is no invite text, by what the capture did with the meeting. */
export function noInviteText(status: string | undefined): string {
  switch (status) {
    case "opened":
    case "opened_empty":
      return "The invite has no description. The last capture opened it and found none.";
    case "no_tile":
      return "Not captured yet: the last capture couldn't find this meeting on the calendar page. The next one tries again.";
    case "budget":
      return "Not captured yet: the last capture ran out of time before this meeting. The next one tries again.";
    default:
      return "No description yet. It comes with the next capture that reads this meeting.";
  }
}

const FOUND: [string, string][] = [
  ["Meetings queued for detail", "domDetailAttempted"],
  ["Meetings opened", "domDetailOpened"],
  ["Not found on the page", "domDetailNoTile"],
  ["Skipped, out of time", "domDetailSkipped"],
  ["Join links from invite text", "detailGainedJoinUrl"],
  ["Join links from a button", "joinFromAnchor"],
  ["Join links from the page", "joinFromMarkup"],
  ["Join links from invite HTML", "joinFromResponseBody"],
  ["Meetings in Outlook's own cache", "idbMeetingLike"],
  ["Invite texts added", "detailGainedBody"],
  ["Attendee lists added", "detailGainedAttendees"],
  ["Outlook replies read", "responsesMatched"],
];

/** The last capture's own counts, those it has. */
export function captureCounts(diag: Record<string, unknown>): { label: string; value: number }[] {
  return FOUND.flatMap(([label, key]) =>
    (typeof diag[key] === "number" ? [{ label, value: diag[key] }] : []));
}
