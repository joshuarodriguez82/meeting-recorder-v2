import { describe, expect, it } from "vitest";
import type { SessionSummary } from "./api";
import { countUnnamed, hubMeetingsToFix, isUnnamed } from "./hub-meetings";

const row = (o: Partial<SessionSummary>) =>
  ({ session_id: "s", has_summary: true, client: "Acme", ...o }) as SessionSummary;

describe("isUnnamed", () => {
  it("knows the diarizer's labels from names", () => {
    for (const n of ["", undefined, "SPEAKER_03", "Speaker 3", "SPEAKER_9F2A"])
      expect(isUnnamed(n)).toBe(true);
    for (const n of ["Jane Doe", "You", "Speaker Roe"])
      expect(isUnnamed(n)).toBe(false);
  });
  it("does not count the lines nobody could be matched to", () => {
    expect(countUnnamed({
      SPEAKER_00: "You", SPEAKER_01: "SPEAKER_01", SPEAKER_UNKNOWN: "SPEAKER_UNKNOWN",
    })).toBe(1);
    expect(countUnnamed({ SPEAKER_01: { display_name: "SPEAKER_01" } })).toBe(1);
  });
});

describe("hubMeetingsToFix", () => {
  it("lists what is not sent and what is sent without names", () => {
    const found = hubMeetingsToFix([
      row({ session_id: "fine", speakers: { SPEAKER_00: "Jane Doe" } }),
      row({ session_id: "unnamed", speakers: { SPEAKER_00: "SPEAKER_00" } }),
      row({ session_id: "no-client", client: " ", speakers: { SPEAKER_00: "SPEAKER_00" } }),
      row({ session_id: "not-processed", client: "", has_summary: false }),
    ]);
    expect(found.noClient.map((s) => s.session_id)).toEqual(["no-client"]);
    expect(found.unnamed.map((m) => [m.session.session_id, m.count])).toEqual([["unnamed", 1]]);
  });
});
