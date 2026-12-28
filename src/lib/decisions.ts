/** The decisions written in a meeting's notes, as rows. */

export interface ParsedDecision {
  title: string;
  decided: string;
  rationale: string;
  alternatives: string;
  owner: string;
  impact: string;
  /** What its saved status is filed under, hashed. */
  hashSource: string;
}

const BLOCK_RE = /##\s*(?:Decision:?\s*)?(?<title>.+?)\n(?<body>(?:[-*].*(?:\n|$))+)/gi;
const BULLET_RE = /^[-*]\s*\*\*(?<key>[^:*]+)(?::|\*\*:)\s*\*?\*?\s*(?<value>.*)$/gm;

export function parseDecisions(text: string | null | undefined): ParsedDecision[] {
  if (!text || text.toLowerCase().slice(0, 80).includes("no decisions")) return [];
  const out: ParsedDecision[] = [];
  for (const m of text.matchAll(BLOCK_RE)) {
    const title = (m.groups?.title || "").trim().replace(/[*#:]/g, "");
    const fields: Record<string, string> = {};
    for (const b of (m.groups?.body || "").matchAll(BULLET_RE)) {
      fields[(b.groups?.key || "").trim().toLowerCase()] = (b.groups?.value || "").trim();
    }
    const decided = fields["decided"] || "";
    out.push({
      title,
      decided,
      rationale: fields["rationale"] || "",
      alternatives: fields["alternatives considered"] || "",
      owner: fields["owner"] || "",
      impact: fields["impact"] || "",
      // Title and text: a title alone repeats ("Architecture decision"),
      // and the rationale may be worded differently when the meeting is
      // processed again. Changing this loses every saved status.
      hashSource: `${title}|${decided}`,
    });
  }
  return out;
}
