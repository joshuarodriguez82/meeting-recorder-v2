/** Sources named inside a text the AI wrote. */

export type CitedPart =
  | { kind: "text"; text: string }
  /** A past meeting: [ABC123], or [ABC123 @ 12:34] for a moment in it. */
  | { kind: "meeting"; id: string; at?: string }
  /** A file in the client's knowledge folder: [DOC: Acme SOW.docx]. */
  | { kind: "document"; name: string };

const CITATION = /\[DOC:\s*([^\]]{1,120})\]|\[([A-Za-z0-9]{4,16})(?:\s+@\s+(\d+:\d{2}))?\]/g;

/** `text` with its sources apart. Only a meeting in `known` is one:
 *  "[Owner]" in an action item looks the same. */
export function citedParts(text: string, known: ReadonlySet<string>): CitedPart[] {
  const out: CitedPart[] = [];
  let from = 0;
  for (const m of text.matchAll(CITATION)) {
    if (m[1] === undefined && !known.has(m[2])) continue;
    if (m.index > from) out.push({ kind: "text", text: text.slice(from, m.index) });
    out.push(m[1] !== undefined
      ? { kind: "document", name: m[1].trim() } : { kind: "meeting", id: m[2], at: m[3] });
    from = m.index + m[0].length;
  }
  if (from < text.length) out.push({ kind: "text", text: text.slice(from) });
  return out;
}
