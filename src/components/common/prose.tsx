import { Fragment, type ReactNode } from "react";
import Box from "@cloudscape-design/components/box";
import { boldParts, parseMeetingText, type TextBlock } from "@/lib/meeting-text";

/** Draws a piece of a line, for text that has links of its own in it. */
type Inline = (text: string) => ReactNode;
const plain: Inline = (text) => text;

const draw = (text: string, inline: Inline): ReactNode =>
  boldParts(text).map((p, i) => (p.bold
    ? <strong key={i}>{inline(p.text)}</strong>
    : <Fragment key={i}>{inline(p.text)}</Fragment>));

const MARK = { true: "☑ ", false: "☐ " } as const;

/** Bullets that follow each other, as lists inside lists. */
function Bullets({ items, line }: {
  items: Extract<TextBlock, { kind: "bullet" }>[];
  line: Inline;
}) {
  const base = Math.min(...items.map((i) => i.depth));
  const groups: { own: (typeof items)[number] | null; under: typeof items }[] = [];
  for (const item of items) {
    if (item.depth === base) groups.push({ own: item, under: [] });
    else if (groups.length) groups[groups.length - 1].under.push(item);
    else groups.push({ own: null, under: [item] });
  }
  // The text can speak of "item 3", so a number is always the one it had.
  const List = groups.some((g) => g.own?.number !== undefined) ? "ol" : "ul";
  return (
    <List>
      {groups.map(({ own, under }, i) => (
        <li
          key={i}
          value={own?.number}
          className={own?.number !== undefined ? undefined
            : own?.done !== undefined ? "check" : "bullet"}
        >
          {own?.done !== undefined && (
            <span role="img" aria-label={own.done ? "Done" : "Open"}>{MARK[`${own.done}`]}</span>
          )}
          {own && line(own.text)}
          {under.length > 0 && <Bullets items={under} line={line} />}
        </li>
      ))}
    </List>
  );
}

/** Text the app's AI wrote, as headings, lists and tables. */
export function Prose({ markdown, inline = plain }: { markdown: string; inline?: Inline }) {
  const line: Inline = (text) => draw(text, inline);
  const blocks = parseMeetingText(markdown);
  const out: ReactNode[] = [];
  for (let i = 0; i < blocks.length; i += 1) {
    const b = blocks[i];
    if (b.kind === "bullet") {
      const run = [b];
      while (blocks[i + 1]?.kind === "bullet") {
        i += 1;
        run.push(blocks[i] as typeof b);
      }
      out.push(<Bullets key={i} items={run} line={line} />);
    } else if (b.kind === "heading") {
      out.push(<Box key={i} variant="h3" padding={{ top: out.length ? "s" : "n" }}>{b.text}</Box>);
    } else if (b.kind === "table") {
      out.push(
        <div key={i} className="prose-table">
          <table>
            <thead><tr>{b.header.map((h, k) => <th key={k} scope="col">{line(h)}</th>)}</tr></thead>
            <tbody>
              {b.rows.map((r, k) => (
                <tr key={k}>{r.map((c, n) => <td key={n}>{line(c)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>);
    } else {
      out.push(<p key={i}>{line(b.text)}</p>);
    }
  }
  return <div className="prose-text">{out}</div>;
}
