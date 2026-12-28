import { describe, expect, it } from "vitest";
import type { HubProgress, SessionSummary } from "./api";
import { describeHubProgress, hubSending } from "./hub-progress";

const run = (o: Partial<HubProgress> = {}): HubProgress =>
  ({ total: 4, sent: 1, failed: [], waiting: 0, finished_at: null, ...o });
const at = "2026-12-28T01:14:30+00:00";

describe("hubSending", () => {
  it("is true only while a run goes on", () => {
    expect(hubSending(null)).toBe(false);
    expect(hubSending(run({ total: 0, sent: 0 }))).toBe(false);
    expect(hubSending(run())).toBe(true);
    expect(hubSending(run({ finished_at: at }))).toBe(false);
  });
});

describe("describeHubProgress", () => {
  it("says nothing before the first run", () => {
    expect(describeHubProgress(run({ total: 0, sent: 0 }), [])).toBeNull();
  });
  it("counts what is through, also what failed, and what waits", () => {
    const v = describeHubProgress(run({
      failed: [{ session_id: "a", reason: "no" }], waiting: 1 }), [])!;
    expect(v.percent).toBe(50);
    expect(v.title).toContain("2 of 4 meetings done");
    expect(v.title).toContain("could not be reached for 1");
  });
  it("says when it is finished, and whether all arrived", () => {
    const all = describeHubProgress(run({ sent: 4, finished_at: at }), [])!;
    expect(all.title).toContain("Finished");
    expect(all.title).toContain("4 of 4 meetings done");
    expect(all.title).toContain("edited or deleted on the hub is left as it is");
    const some = describeHubProgress(run({
      sent: 3, failed: [{ session_id: "a", reason: "no" }], finished_at: at }), [])!;
    expect(some.title).toContain("3 of 4 meetings done");
    expect(some.percent).toBe(100);
  });
  it("puts meetings with the same reason together, by name", () => {
    const sessions = [
      { session_id: "a", display_name: "Acme weekly" }] as SessionSummary[];
    const v = describeHubProgress(run({ failed: [
      { session_id: "a", reason: "token rejected" },
      { session_id: "b", reason: "token rejected" },
      { session_id: "c", reason: "too long" }] }), sessions)!;
    expect(v.problems).toEqual([
      { reason: "token rejected", meetings: ["Acme weekly", "b"] },
      { reason: "too long", meetings: ["c"] }]);
  });
});
