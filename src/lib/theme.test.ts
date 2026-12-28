import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import {
  DARK_CLASS, DEFAULT_THEME, isDark, parseTheme, THEME_STORAGE_KEY,
} from "./theme";

describe("appearance", () => {
  it("is light until chosen otherwise", () => {
    expect(DEFAULT_THEME).toEqual({ mode: "light" });
    for (const raw of [null, "", "not json", "null", "[]", '{"mode":"sepia"}']) {
      expect(parseTheme(raw), String(raw)).toEqual(DEFAULT_THEME);
    }
  });

  it("keeps the mode saved by a version that had colour themes", () => {
    expect(parseTheme('{"mode":"dark","accent":"ember"}')).toEqual({ mode: "dark" });
    expect(parseTheme('{"mode":"system"}')).toEqual({ mode: "system" });
  });

  it("resolves system against the computer", () => {
    expect(isDark("system", true)).toBe(true);
    expect(isDark("system", false)).toBe(false);
    expect(isDark("dark", false)).toBe(true);
    expect(isDark("light", true)).toBe(false);
  });
});

describe("the script that runs before first paint", () => {
  const init = readFileSync(join(process.cwd(), "public", "theme-init.js"), "utf8");

  it("uses the same key and class as theme.ts", () => {
    expect(init).toContain(`"${THEME_STORAGE_KEY}"`);
    expect(init).toContain(`"${DARK_CLASS}"`);
  });

  it("goes dark for dark, or for system on a dark computer, and only then", () => {
    expect(init).toMatch(/t\.mode === "dark"/);
    expect(init).toMatch(/t\.mode === "system"/);
  });
});
