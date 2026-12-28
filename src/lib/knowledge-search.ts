/** Looking for words in the meetings, without the backend. */

import type { SessionSummary } from "@/lib/api";

export interface WordHit {
  meeting: SessionSummary;
  /** The words around what was found, in one line. */
  snippet: string;
  transcript: boolean;
}

function around(text: string, at: number, length: number): string {
  const from = Math.max(0, at - 80);
  const to = Math.min(text.length, at + length + 80);
  return (from > 0 ? "…" : "") + text.slice(from, to).replace(/\s+/g, " ").trim()
    + (to < text.length ? "…" : "");
}

/** Without the marks notes are written with: "- [ ] **Jane**" as "Jane". */
const unmarked = (text: string) =>
  text.replace(/^[ \t]*(?:#{1,6}|[-*+])[ \t]+(?:\[[ xX]\][ \t]*)?/gm, "").replace(/\*\*|__/g, "");

/** Everything known of a meeting but its transcript. */
const notesOf = (m: SessionSummary) => [
  m.display_name, m.client, m.project, m.summary, m.action_items, m.decisions, m.requirements,
].map((t) => unmarked(t || "")).join("\n");

/** Where `words` stand, whatever the capitals: in the notes, and for
 *  the rest in the transcripts there are. */
export function findWords(
  meetings: readonly SessionSummary[], words: string, transcripts: Readonly<Record<string, string | null>> = {},
): { hits: WordHit[]; missed: SessionSummary[] } {
  const wanted = words.trim().toLowerCase();
  const hits: WordHit[] = [];
  const missed: SessionSummary[] = [];
  if (!wanted) return { hits, missed };
  const spoken: WordHit[] = [];
  for (const meeting of meetings) {
    const notes = notesOf(meeting);
    const at = notes.toLowerCase().indexOf(wanted);
    if (at >= 0) {
      hits.push({ meeting, snippet: around(notes, at, wanted.length), transcript: false });
      continue;
    }
    if (!meeting.has_transcript) continue;
    missed.push(meeting);
    const text = transcripts[meeting.session_id] ?? "";
    const said = text.toLowerCase().indexOf(wanted);
    if (said >= 0) spoken.push({ meeting, snippet: around(text, said, wanted.length), transcript: true });
  }
  return { hits: [...hits, ...spoken], missed };
}

const OPENERS = /^(what|why|how|when|where|who|whom|whose|which|did|do|does|is|are|was|were|can|could|should|would|will|has|have|had|any)\b/i;

/** Reads like a question and not like words to look for. */
export function isQuestion(text: string): boolean {
  const t = text.trim();
  return t.endsWith("?") || (OPENERS.test(t) && t.split(/\s+/).length >= 4);
}
