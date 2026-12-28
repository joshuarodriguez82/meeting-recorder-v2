import Box from "@cloudscape-design/components/box";
import type { ReferencedDocument } from "@/lib/api";
import { counted } from "@/lib/table-prefs";

/** The files of the client's knowledge folder a brief is from. */
export function DocumentsUsed({ documents }: { documents: readonly ReferencedDocument[] }) {
  if (!documents.length) return null;
  return (
    <div>
      <Box variant="awsui-key-label">Documents used</Box>
      <ul className="plain-list">
        {documents.map((d) => (
          <li key={d.doc_path || d.doc_name} title={d.doc_path || undefined}>
            {d.doc_name}, {counted(d.chunk_count, ["excerpt", "excerpts"])}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** "3 past meetings and 1 document". */
export const readFrom = (meetings: number, documents: number) =>
  counted(meetings, ["past meeting", "past meetings"])
  + (documents ? ` and ${counted(documents, ["document", "documents"])}` : "");
