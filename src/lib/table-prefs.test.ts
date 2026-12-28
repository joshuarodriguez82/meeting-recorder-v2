import { describe, expect, it } from "vitest";
import { counted, DEFAULT_PAGE_SIZE, parsePageSize } from "./table-prefs";

describe("rows per page", () => {
  it("is what was chosen, and 25 for anything that was never a choice", () => {
    expect(parsePageSize("50")).toBe(50);
    for (const raw of [null, "", "7", "-10", "many", "1e9"]) {
      expect(parsePageSize(raw), String(raw)).toBe(DEFAULT_PAGE_SIZE);
    }
    expect(DEFAULT_PAGE_SIZE).toBe(25);
  });

  it("counts in words", () => {
    expect(counted(1, ["decision", "decisions"])).toBe("1 decision");
    expect(counted(0, ["decision", "decisions"])).toBe("0 decisions");
  });
});
