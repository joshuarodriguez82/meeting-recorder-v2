import { describe, expect, it } from "vitest";
import { insertStamp } from "./insert-stamp";

describe("insertStamp", () => {
  it("puts the stamp at the start of a line at the caret", () => {
    expect(insertStamp("", 0, 75)).toEqual({ text: "[1:15] ", caret: 7 });
    const out = insertStamp("First point", 11, 75);
    expect(out.text).toBe("First point\n[1:15] ");
    expect(out.caret).toBe(out.text.length);
    expect(insertStamp("a\n", 2, 5).text).toBe("a\n[0:05] ");
  });
});
