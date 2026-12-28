import Box from "@cloudscape-design/components/box";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { CoPilotBoardItem, CoPilotTickResponse, SessionFull } from "@/lib/api";
import { followUps, openAsText } from "@/lib/copilot-followups";
import { CopyButton } from "@/components/common/copy-button";

const sectionsOf = (t: CoPilotTickResponse) => ([
  ["Clarifying questions", t.clarifying_questions],
  ["Risks & assumptions", t.risks],
  ["Suggested follow-ups", t.follow_ups],
] as [string, string[] | undefined][]).filter(
  (s): s is [string, string[]] => !!s[1]?.length);

const timeOf = (t: CoPilotTickResponse) =>
  (t.generated_at ? new Date(t.generated_at).toLocaleString() : "");

const sectionText = ([title, items]: [string, string[]]) =>
  `${title}:\n${items.map((i) => `  • ${i}`).join("\n")}`;

const tickText = (t: CoPilotTickResponse) =>
  [timeOf(t) && `=== ${timeOf(t)} ===`, ...sectionsOf(t).map(sectionText)]
    .filter(Boolean).join("\n\n");

/** The Co-Pilot's questions and asks, checked against the transcript
 *  after the call. What is still open comes first: it is left to send. */
function FollowUps({ board }: { board: CoPilotBoardItem[] | undefined }) {
  const f = followUps(board);
  const groups: [string, CoPilotBoardItem[], boolean][] = [
    [f.checked ? "Still open" : "To check", f.open, false],
    ["Partly answered", f.partly, true],
    ["Answered during the call", f.answered, true],
  ];
  if (!groups.some(([, items]) => items.length)) return null;
  return (
    <Container
      header={(
        <Header
          variant="h3"
          description={f.checked
            ? "Checked against the transcript. Suggestions, not commitments: read them before you send any."
            : "Not checked against the transcript yet. Process the meeting to see which were answered."}
          actions={(f.open.length + f.partly.length) > 0
            && <CopyButton text={openAsText(f)} label="Copy open items" />}
        >
          Follow-ups
        </Header>
      )}
    >
      <SpaceBetween size="s">
        {groups.filter(([, items]) => items.length).map(([title, items, answers]) => (
          <div key={title}>
            <Box variant="awsui-key-label">{title} ({items.length})</Box>
            <ul className="plain-list">
              {items.map((i) => (
                <li key={i.id}>
                  {i.text}
                  {answers && i.answer && <Box variant="small" display="block">{i.answer}</Box>}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </SpaceBetween>
    </Container>
  );
}

export function CoPilotTab({ meeting }: { meeting: SessionFull }) {
  const ticks = [...(meeting.copilot_ticks ?? [])].reverse();
  return (
    <SpaceBetween size="m">
      <FollowUps board={meeting.copilot_board} />
      {ticks.length > 0 && (
        <Header
          variant="h3"
          counter={`(${ticks.length})`}
          description="What the Co-Pilot suggested during the call, newest first. Each is about the ten minutes before it."
          actions={<CopyButton text={ticks.map(tickText).join("\n\n---\n\n")} label="Copy all" />}
        >
          Suggestions
        </Header>
      )}
      {ticks.map((t, i) => (
        <Container key={`${t.generated_at}${i}`}>
          <SpaceBetween size="s">
            <Box variant="small">
              {timeOf(t)}{t.segment_count > 0 && ` · ${t.segment_count} lines heard`}{" "}
              <CopyButton icon text={tickText(t)} label="Copy these suggestions" />
            </Box>
            {sectionsOf(t).map((s) => (
              <div key={s[0]}>
                <Box variant="awsui-key-label">
                  {s[0]} <CopyButton icon text={sectionText(s)} label={`Copy ${s[0].toLowerCase()}`} />
                </Box>
                <ul className="plain-list">
                  {s[1].map((item, k) => (
                    <li key={k}>{item} <CopyButton icon text={item} label="Copy this one" /></li>
                  ))}
                </ul>
              </div>
            ))}
          </SpaceBetween>
        </Container>
      ))}
    </SpaceBetween>
  );
}
