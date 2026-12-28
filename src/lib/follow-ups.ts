/** The action items written in each meeting's notes, as rows. */

import { computeItemHash, type ItemStatusDoc, type SessionSummary } from "@/lib/api";

export interface ParsedFollowUp {
  owner: string;
  description: string;
  due: string;
  /** Ticked in the notes themselves. */
  done: boolean;
  /** What its saved status is filed under, hashed. */
  hashSource: string;
}

const LINE_RE = /^\s*-\s*\[(?<status>[ xX])\]\s*(?<rest>.+)$/gm;
const OWNER_RE = /\*\*(?<owner>[^*]+)\*\*\s*:\s*(?<desc>.+)/;
const DUE_RE = /\(Due:\s*(?<due>[^)]+)\)/i;

export function parseFollowUps(text: string | null | undefined): ParsedFollowUp[] {
  return [...(text ?? "").matchAll(LINE_RE)].map((m) => {
    const rest = (m.groups?.rest ?? "").trim();
    const named = rest.match(OWNER_RE)?.groups;
    const owner = named ? named.owner.trim().replace(/^\[|\]$/g, "") : "";
    const text = named ? named.desc.trim() : rest;
    const due = text.match(DUE_RE)?.groups?.due.trim() ?? "";
    const description = due ? text.replace(DUE_RE, "").trim() : text;
    return {
      owner,
      description,
      due,
      done: m.groups?.status.toLowerCase() === "x",
      // Without the tick, so that a meeting processed again still finds
      // its saved statuses. Changing this loses every one of them.
      hashSource: `${owner.trim()}|${description.trim()}`,
    };
  });
}

const SPEAKER_TAG_RE = /^\s*SPEAKER[_\s]*0*(\d+)\s*$/i;

/** The notes can name a speaker by the tag it had before it was given a
 *  name ("SPEAKER_03"): the name it has now. */
export function resolveOwner(owner: string, speakers: Record<string, string> | undefined): string {
  if (!owner || !speakers) return owner;
  if (speakers[owner]) return speakers[owner];
  const n = owner.match(SPEAKER_TAG_RE)?.[1];
  if (!n) return owner;
  const tags = [n.padStart(2, "0"), n, n.padStart(3, "0")].map((d) => `SPEAKER_${d}`);
  return tags.map((t) => speakers[t]).find(Boolean) ?? owner;
}

export interface FollowUp extends Omit<ParsedFollowUp, "hashSource"> {
  itemHash: string;
  client: string;
  project: string;
  meeting: string;
  sessionId: string;
  startedAt: string;
}

/** Two meetings can hold the same words, so the hash alone is not one. */
export const followUpId = (f: Pick<FollowUp, "sessionId" | "itemHash">) => `${f.sessionId}|${f.itemHash}`;

export async function readFollowUps(sessions: readonly SessionSummary[]): Promise<FollowUp[]> {
  const perMeeting = await Promise.all(sessions.map((s) => Promise.all(
    parseFollowUps(s.action_items).map(async ({ hashSource, ...f }): Promise<FollowUp> => ({
      ...f,
      owner: resolveOwner(f.owner, s.speakers),
      itemHash: await computeItemHash(hashSource),
      client: s.client,
      project: s.project,
      meeting: s.display_name,
      sessionId: s.session_id,
      startedAt: s.started_at ?? "",
    })))));
  return perMeeting.flat();
}

/** With what was ticked in the app, which wins over the notes. */
export function withSaved(
  items: readonly FollowUp[], saved: Record<string, ItemStatusDoc>,
): FollowUp[] {
  return items.map((f) => {
    const entry = saved[f.sessionId]?.follow_ups?.[f.itemHash];
    return entry ? { ...f, done: !!entry.done } : f;
  });
}
