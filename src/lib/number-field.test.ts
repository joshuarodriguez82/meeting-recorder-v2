import { describe, expect, it } from "vitest";
import { settledNumber, typedNumber } from "./number-field";

const limits = { min: 15, max: 300 };

describe("number fields", () => {
  it("waits for a number within the limits", () => {
    expect(typedNumber("1", limits)).toBeNull();
    expect(typedNumber("15", limits)).toBe(15);
    expect(typedNumber("301", limits)).toBeNull();
    expect(typedNumber("20.5", limits)).toBeNull();
    expect(typedNumber("", { min: 0, max: 5 })).toBeNull();
  });

  it("settles on the nearest one allowed", () => {
    expect(settledNumber("1", 45, limits)).toBe(15);
    expect(settledNumber("900", 45, limits)).toBe(300);
    expect(settledNumber("20.6", 45, limits)).toBe(21);
  });

  it("goes back to what was there when emptied", () => {
    expect(settledNumber("", 45, limits)).toBe(45);
    expect(settledNumber(" ", 45, limits)).toBe(45);
    expect(settledNumber("abc", 45, limits)).toBe(45);
  });
});
