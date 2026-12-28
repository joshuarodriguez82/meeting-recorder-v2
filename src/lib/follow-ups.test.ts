import { describe, expect, it } from "vitest";
import type { SessionSummary } from "./api";
import { parseFollowUps, readFollowUps, resolveOwner, withSaved } from "./follow-ups";

const NOTES = `Intro
- [ ] **Jane Doe**: Send the export (due: Friday)
- [x] **[John Roe]**: Confirm the numbers
- [ ] Book the review
- not an action`;

describe("parseFollowUps", () => {
  it("reads who, what, by when and whether it is done", () => {
    expect(parseFollowUps(NOTES)).toEqual([
      { owner: "Jane Doe", description: "Send the export", due: "Friday", done: false, hashSource: "Jane Doe|Send the export" },
      { owner: "John Roe", description: "Confirm the numbers", due: "", done: true, hashSource: "John Roe|Confirm the numbers" },
      { owner: "", description: "Book the review", due: "", done: false, hashSource: "|Book the review" },
    ]);
  });
  it("has nothing to read in a meeting without notes", () => {
    expect(parseFollowUps(null)).toEqual([]);
  });
});

it("gives a speaker tag the name it has now", () => {
  const speakers = { SPEAKER_03: "Jane Doe" };
  expect(["SPEAKER_03", "Speaker 3", "speaker_003", "John Roe", "SPEAKER_04"]
    .map((o) => resolveOwner(o, speakers)))
    .toEqual(["Jane Doe", "Jane Doe", "Jane Doe", "John Roe", "SPEAKER_04"]);
});

it("lets what was ticked in the app win over the notes", async () => {
  const meeting = {
    session_id: "s1", display_name: "Kickoff", client: "Acme", project: "Pilot",
    started_at: "2026-03-01T09:00:00", action_items: NOTES,
  } as SessionSummary;
  const items = await readFollowUps([meeting]);
  const entry = (done: boolean) => ({ done, updated_at: "" });
  expect(withSaved(items, { s1: {
    follow_ups: { [items[0].itemHash]: entry(true), [items[1].itemHash]: entry(false) }, decisions: {},
  } }).map((f) => f.done)).toEqual([true, false, false]);
});
