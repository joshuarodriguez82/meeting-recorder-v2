import { expect, it } from "vitest";
import { shortDate } from "./short-date";

it("leaves out this year, and nothing else", () => {
  const now = new Date("2026-12-28T12:00:00");
  const plain = (s: string) => s.replace(/\s/g, " ");
  expect(plain(shortDate("2026-12-28T10:00:00", now, "en-US"))).toBe("Dec 28, 10:00 AM");
  expect(plain(shortDate("2025-12-28T10:00:00", now, "en-US"))).toBe("Dec 28, 2025, 10:00 AM");
  expect(shortDate("", now)).toBe("-");
  expect(shortDate(null, now)).toBe("-");
});
