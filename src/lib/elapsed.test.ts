import { describe, expect, it } from "vitest";
import { clock } from "./elapsed";

describe("the recording clock", () => {
  it("counts minutes and seconds, and hours only once there are some", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(65)).toBe("1:05");
    expect(clock(3599)).toBe("59:59");
    expect(clock(3725)).toBe("1:02:05");
  });
});
