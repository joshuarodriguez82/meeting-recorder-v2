import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runInNewContext } from "node:vm";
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

  /** The classes it leaves on <html> and <body>. */
  function run(saved: string | null, computerDark = false) {
    const classes = () => {
      const set = new Set<string>();
      return { set, classList: { add: (c: string) => set.add(c) } };
    };
    const html = classes();
    const body = classes();
    const document: { documentElement: object; body: object | null } =
      { documentElement: html, body: null };
    runInNewContext(init, {
      document,
      localStorage: { getItem: () => saved },
      window: { matchMedia: () => ({ matches: computerDark }) },
      MutationObserver: class {
        constructor(private changed: (_: unknown, o: unknown) => void) {}
        disconnect() {}
        observe() {
          this.changed(null, this); // <head> filled: still no body
          document.body = body;
          this.changed(null, this);
        }
      },
    });
    return [...html.set, ...body.set];
  }

  it("goes dark for dark, or for system on a dark computer, and only then", () => {
    const dark = ["dark", DARK_CLASS];
    expect(run('{"mode":"dark"}')).toEqual(dark);
    expect(run('{"mode":"dark","accent":"ember"}')).toEqual(dark);
    expect(run('{"mode":"system"}', true)).toEqual(dark);
    for (const raw of [null, "not json", '{"mode":"light"}', '{"mode":"system"}']) {
      expect(run(raw), String(raw)).toEqual([]);
    }
    expect(run(null, true)).toEqual([]);
  });
});
