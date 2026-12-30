import { expect, it } from "vitest";
import { calendarDay, isoDay, shortDate, unnamedMeeting } from "./short-date";

it("leaves out this year, and nothing else", () => {
  const now = new Date("2026-12-28T12:00:00");
  const plain = (s: string) => s.replace(/\s/g, " ");
  expect(plain(shortDate("2026-12-28T10:00:00", now, "en-US"))).toBe("Dec 28, 10:00 AM");
  expect(plain(shortDate("2025-12-28T10:00:00", now, "en-US"))).toBe("Dec 28, 2025, 10:00 AM");
  // Safari's engine says "Dec 28 at 10:00 AM" when asked for both at once.
  const both = Date.prototype.toLocaleString;
  Date.prototype.toLocaleString = () => "Dec 28 at 10:00 AM";
  try {
    expect(plain(shortDate("2026-12-28T10:00:00", now, "en-US"))).toBe("Dec 28, 10:00 AM");
  } finally {
    Date.prototype.toLocaleString = both;
  }
  expect(shortDate("", now)).toBe("-");
  expect(shortDate(null, now)).toBe("-");
});

it("keeps a day the same day west of London", () => {
  const zone = process.env.TZ;
  process.env.TZ = "America/Denver";
  try {
    // What reading it as a moment does.
    expect(new Date("2026-10-05").toLocaleDateString("en-US")).toBe("10/4/2026");
    expect(calendarDay("2026-10-05", "en-US")).toBe("10/5/2026");
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
  expect(calendarDay("")).toBe("");
  expect(calendarDay("next week")).toBe("");
});

it("names a meeting by the day it is here", () => {
  const tz = process.env.TZ;
  try {
    for (const zone of ["America/Los_Angeles", "Asia/Tokyo", "UTC"]) {
      process.env.TZ = zone;
      expect(isoDay(new Date(2026, 11, 30, 20, 5))).toBe("2026-12-30");
      expect(isoDay(new Date(2026, 0, 5, 0, 5))).toBe("2026-01-05");
      expect(unnamedMeeting(new Date(2026, 11, 30, 9, 5))).toBe("2026-12-30 0905 Meeting");
    }
    process.env.TZ = "America/New_York";
    expect(isoDay(new Date("2026-12-31T01:30:00Z"))).toBe("2026-12-30");
  } finally {
    if (tz === undefined) delete process.env.TZ;
    else process.env.TZ = tz;
  }
});
