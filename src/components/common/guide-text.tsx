import { useMemo, type ReactNode } from "react";
import Link from "@cloudscape-design/components/link";
import { guideParts } from "@/lib/guide";
import { Prose } from "./prose";

/** Goes to a page of the app, and for Settings to one of its tabs. */
export type OpenPage = (page: string, tab?: string) => void;

/** Text of the guide or the tour, with its links to pages, topics and
 *  the web. */
export function GuideText({ text, onPage, onTopic }: {
  text: string;
  onPage: OpenPage;
  onTopic?: (id: string) => void;
}) {
  const inline = useMemo(() => function Linked(line: string): ReactNode {
    return guideParts(line).map((p, i) => {
      if (p.kind === "text") return p.text;
      if (p.kind === "code") return <code key={i}>{p.text}</code>;
      if (p.kind === "web") {
        return (
          <Link key={i} href={p.to} external externalIconAriaLabel="opens in your browser">
            {p.text}
          </Link>
        );
      }
      return (
        <Link
          key={i}
          href="#"
          onFollow={(e) => {
            e.preventDefault();
            if (p.kind === "page") onPage(p.to, p.tab);
            else onTopic?.(p.to);
          }}
        >
          {p.text}
        </Link>
      );
    });
  }, [onPage, onTopic]);
  return <Prose markdown={text} inline={inline} />;
}
