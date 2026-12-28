/**
 * The markdown the app's own prompts produce (summary, action items,
 * decisions, requirements, recap), as blocks to draw.
 *
 * Headings, bullets with their depth, numbers, check boxes, tables and bold. What
 * it does not know it leaves as the text it was: a meeting's words must
 * never go missing because of how they were marked up.
 */

export type TextBlock =
  | { kind: "heading"; text: string }
  | { kind: "bullet"; text: string; depth: number; done?: boolean; number?: number }
  | { kind: "text"; text: string }
  | { kind: "table"; header: string[]; rows: string[][] };

const cells = (line: string) =>
  line.replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
const isRow = (line: string | undefined) => !!line && /^\|.*\|$/.test(line);
const isRule = (line: string | undefined) => !!line && /^\|[\s:|-]+\|$/.test(line) && line.includes("-");

export function parseMeetingText(markdown: string | null | undefined): TextBlock[] {
  const lines = (markdown ?? "").split(/\r?\n/);
  const blocks: TextBlock[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (!line || /^([-*_])\1{2,}$/.test(line)) continue;

    if (isRow(line) && isRule(lines[i + 1]?.trim())) {
      const rows: string[][] = [];
      let j = i + 2;
      for (; isRow(lines[j]?.trim()); j += 1) rows.push(cells(lines[j].trim()));
      blocks.push({ kind: "table", header: cells(line), rows });
      i = j - 1;
      continue;
    }
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (heading) {
      blocks.push({ kind: "heading", text: heading[1].replace(/\*\*/g, "") });
      continue;
    }
    const bullet = lines[i].match(/^(\s*)(?:[-*•]|(\d{1,3})[.)])\s+(?:\[([ xX])\]\s+)?(.*)$/);
    if (bullet) {
      const indent = bullet[1].replace(/\t/g, "  ").length;
      blocks.push({
        kind: "bullet",
        text: bullet[4],
        depth: Math.min(3, Math.floor(indent / 2)),
        ...(bullet[2] === undefined ? {} : { number: Number(bullet[2]) }),
        ...(bullet[3] === undefined ? {} : { done: bullet[3] !== " " }),
      });
      continue;
    }
    blocks.push({ kind: "text", text: line });
  }
  return blocks;
}

/** The parts of a line, and which are bold. */
export function boldParts(text: string): { text: string; bold: boolean }[] {
  return text.split(/(\*\*.+?\*\*)/).filter(Boolean).map((part) => (
    /^\*\*.+\*\*$/.test(part)
      ? { text: part.slice(2, -2), bold: true }
      : { text: part, bold: false }));
}
