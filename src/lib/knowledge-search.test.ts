import { expect, it } from "vitest";
import type { SessionSummary } from "@/lib/api";
import { findWords, isQuestion } from "./knowledge-search";

const meeting = (id: string, summary: string, has_transcript = true) =>
  ({ session_id: id, display_name: `Meeting ${id}`, summary, has_transcript }) as SessionSummary;

it("finds words in the notes first, then in transcripts", () => {
  const all = [meeting("a", "Nothing here"), meeting("b", "The Billing\nqueue (first)"), meeting("c", "No", false)];
  expect(findWords(all, "billing").hits.map((h) => [h.meeting.session_id, h.snippet, h.transcript]))
    .toEqual([["b", "Meeting b The Billing queue (first)", false]]);
  // Without a transcript there is nothing more to read.
  expect(findWords(all, "billing").missed.map((m) => m.session_id)).toEqual(["a"]);
  const { hits } = findWords(all, "BILLING", { a: "and then billing came up" });
  expect(hits.map((h) => [h.meeting.session_id, h.transcript])).toEqual([["b", false], ["a", true]]);
  expect(findWords([meeting("d", "## Next\n- [ ] **Jane**: call **Bob**")], "jane: call bob").hits[0].snippet)
    .toBe("Meeting d Next Jane: call Bob");
  expect(findWords(all, "  ").hits).toEqual([]);
  // What means something in a pattern is only a sign here.
  expect(findWords(all, "(first").hits).toHaveLength(1);
});

it("shows only what is around the words", () => {
  const { snippet } = findWords([meeting("a", `${"x".repeat(200)} billing ${"y".repeat(200)}`)], "billing").hits[0];
  expect(snippet.startsWith("…x")).toBe(true);
  expect(snippet.endsWith("y…")).toBe(true);
  expect(snippet.length).toBeLessThan(180);
});

it("tells a question from words", () => {
  expect(["when is go-live?", "who owns the call export"].every(isQuestion)).toBe(true);
  expect(["billing queue", "who is", "Which"].some(isQuestion)).toBe(false);
});
