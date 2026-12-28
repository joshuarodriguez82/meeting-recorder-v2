import { useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import SpaceBetween from "@cloudscape-design/components/space-between";
import TextFilter from "@cloudscape-design/components/text-filter";
import type { SessionFull } from "@/lib/api";
import { clock } from "@/lib/elapsed";
import { counted } from "@/lib/table-prefs";
import { CopyButton } from "@/components/common/copy-button";

export function TranscriptTab({ meeting }: { meeting: SessionFull }) {
  const [find, setFind] = useState("");
  const lines = useMemo(() => meeting.segments.map((s) => ({
    at: clock(s.start),
    name: meeting.speakers[s.speaker_id]?.display_name || s.speaker_id,
    text: s.text,
  })), [meeting.segments, meeting.speakers]);
  const wanted = find.trim().toLowerCase();
  const shown = wanted
    ? lines.filter((l) => `${l.name} ${l.text}`.toLowerCase().includes(wanted))
    : lines;

  return (
    <SpaceBetween size="s">
      <SpaceBetween direction="horizontal" size="xs">
        <TextFilter
          filteringText={find}
          filteringPlaceholder="Find in the transcript"
          filteringAriaLabel="Find in the transcript"
          countText={counted(shown.length, ["line", "lines"])}
          onChange={({ detail }) => setFind(detail.filteringText)}
        />
        <CopyButton
          text={lines.map((l) => `[${l.at}] ${l.name}: ${l.text}`).join("\n")}
          label="Copy transcript"
        />
      </SpaceBetween>
      {!shown.length && <Box color="text-body-secondary">No line matches.</Box>}
      <div className="transcript">
        {shown.map((l, i) => (
          <div key={i}>
            <Box variant="small"><strong>{l.name}</strong> {l.at}</Box>
            <div>{l.text}</div>
          </div>
        ))}
      </div>
    </SpaceBetween>
  );
}
