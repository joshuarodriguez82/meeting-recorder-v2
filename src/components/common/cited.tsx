import type { ReactNode } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import type { SemanticSearchResult } from "@/lib/api";
import { citedParts } from "@/lib/citations";
import { clock } from "@/lib/elapsed";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { MeetingLink } from "./meeting-link";

/** For <Prose inline>: the meetings a text names, by name and not by id,
 *  as links where one can be opened, and the documents by theirs.
 *  `meetings` are those it can be from. */
export function citedInline(meetings: ReadonlyMap<string, string>, onOpen?: OpenMeeting) {
  const known = new Set(meetings.keys());
  return function Cited(text: string): ReactNode {
    return citedParts(text, known).map((p, i) => {
      if (p.kind === "text") return p.text;
      if (p.kind === "document") return <Badge key={i}>{p.name}</Badge>;
      const name = [meetings.get(p.id) || p.id, p.at].filter(Boolean).join(", ");
      return onOpen
        ? <MeetingLink key={i} id={p.id} name={name} onOpen={onOpen} />
        : <strong key={i}>({name})</strong>;
    });
  };
}

/** The meetings among what an answer was made from. */
export const sourceNames = (sources: readonly SemanticSearchResult[]) =>
  new Map(sources.flatMap((s) => (s.source === "document" ? [] : [[s.session_id, s.display_name] as const])));

/** What an answer was made from. A document is not a meeting, and has
 *  nothing to open. */
export function SourceList({ sources, onOpen }: {
  sources: readonly SemanticSearchResult[]; onOpen?: OpenMeeting;
}) {
  return (
    <div>
      <Box variant="awsui-key-label">Sources</Box>
      <ul className="plain-list">
        {sources.map((s, i) => (s.source === "document" ? (
          <li key={i} title={s.doc_path || undefined}>{s.doc_name || "Untitled document"}, a document</li>
        ) : (
          <li key={i} title={s.text}>
            {onOpen
              ? <MeetingLink id={s.session_id} name={s.display_name} onOpen={onOpen} />
              : s.display_name || "Untitled meeting"}
            , at {clock(s.start_s)}
          </li>
        )))}
      </ul>
    </div>
  );
}
