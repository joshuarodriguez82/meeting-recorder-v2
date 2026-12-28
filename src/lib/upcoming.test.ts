import { describe, expect, it } from "vitest";
import {
  autoRecordBlock, canonicalSubject, captureCounts, dayName, isAllDay, noInviteText, timeAgo,
} from "./upcoming";

const at = (subject: string, start = "2026-03-02T10:00:00", end = "2026-03-02T10:30:00") =>
  ({ subject, start, end });
const none = { subjects: [], patterns: [] };

describe("auto-record and a calendar meeting", () => {
  it("never starts an all-day one", () => {
    expect(isAllDay(at("Out", "2026-03-02T00:00:00", "2026-03-04T00:00:00"))).toBe(true);
    expect(isAllDay(at("Early", "2026-03-02T00:00:00", "2026-03-02T01:00:00"))).toBe(false);
    expect(isAllDay(at("Broken", "", ""))).toBe(false);
    expect(autoRecordBlock(at("Out", "2026-03-02T00:00:00", "2026-03-03T00:00:00"), none))
      .toEqual({ why: "all-day" });
  });

  it("knows a turned-off series when Outlook renames the invite", () => {
    expect(canonicalSubject("Updated! RE:  Weekly   Sync ")).toBe("weekly sync");
    const list = { subjects: ["Weekly Sync"], patterns: [] };
    expect(autoRecordBlock(at("Updated: weekly sync"), list)).toEqual({ why: "subject" });
    expect(autoRecordBlock(at("Weekly Sync 2"), list)).toBeNull();
  });

  it("says which pattern skips it, unless the subject itself is off", () => {
    const list = { subjects: ["Lunch with Acme"], patterns: [" ", "lunch"] };
    expect(autoRecordBlock(at("Team LUNCH"), list)).toEqual({ why: "pattern", pattern: "lunch" });
    expect(autoRecordBlock(at("Lunch with Acme"), list)).toEqual({ why: "subject" });
  });
});

describe("a calendar meeting in words", () => {
  it("names the day", () => {
    const now = new Date(2026, 2, 2, 23, 30);
    expect(dayName(new Date(2026, 2, 2, 8), now)).toBe("Today");
    expect(dayName(new Date(2026, 2, 3, 0, 5), now)).toBe("Tomorrow");
    expect(dayName(new Date(2026, 2, 4, 9), now, "en-US")).toBe("Wed");
  });

  it("says how old a capture is", () => {
    const now = Date.parse("2026-03-02T12:00:00Z");
    expect(timeAgo("2026-03-02T11:48:00Z", now)).toBe("12 min ago");
    expect(timeAgo("2026-03-02T09:45:00Z", now)).toBe("2h 15m ago");
    expect(timeAgo("2026-03-02T12:00:10Z", now)).toBe("just now");
    expect(timeAgo(null, now)).toBeNull();
  });

  it("tells no description from not looked at", () => {
    expect(noInviteText("opened_empty")).toMatch(/has no description/);
    expect(noInviteText("budget")).toMatch(/ran out of time/);
    expect(noInviteText(undefined)).not.toMatch(/has no description/);
  });

  it("lists only the counts a capture has", () => {
    expect(captureCounts({ domDetailOpened: 0, responsesMatched: 4, idbMeetingLike: "x" })).toEqual([
      { label: "Meetings opened", value: 0 }, { label: "Outlook replies read", value: 4 },
    ]);
  });
});
