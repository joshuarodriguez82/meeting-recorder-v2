import { describe, expect, it } from "vitest";
import { findTopics, GUIDE, GUIDE_TOPICS, guideParts } from "./guide";
import { navView } from "./nav";
import { SETTINGS_TABS } from "./settings-tabs";

const parts = GUIDE_TOPICS.flatMap((t) => t.text.split("\n").flatMap(guideParts));

describe("the guide", () => {
  it("has no two topics with one id", () => {
    expect(new Set(GUIDE_TOPICS.map((t) => t.id)).size).toBe(GUIDE_TOPICS.length);
  });
  it("links only to pages, tabs and topics that are there", () => {
    const pages = parts.filter((p) => p.kind === "page");
    expect(pages.length).toBeGreaterThan(20);
    for (const p of pages) {
      expect(navView(p.to), p.to).toBeTruthy();
      if (p.tab) expect([p.to, SETTINGS_TABS.map((t) => t.id)]).toEqual(["settings", expect.arrayContaining([p.tab])]);
    }
    for (const p of parts.filter((x) => x.kind === "guide")) {
      expect(GUIDE_TOPICS.map((t) => t.id)).toContain(p.to);
    }
    for (const p of parts.filter((x) => x.kind === "web")) expect(p.to).toMatch(/^https:\/\//);
  });
  it("leaves no mark-up in the text", () => {
    for (const p of parts.filter((x) => x.kind === "text")) expect(p.text).not.toMatch(/\]\(|`/);
  });
});

describe("guideParts", () => {
  it("tells links and code from text", () => {
    expect(guideParts("See [Settings](page:settings/data), [it](guide:ai) or [the site](https://example.com/a), run `x y`.")).toEqual([
      { kind: "text", text: "See " },
      { kind: "page", text: "Settings", to: "settings", tab: "data" },
      { kind: "text", text: ", " },
      { kind: "guide", text: "it", to: "ai" },
      { kind: "text", text: " or " },
      { kind: "web", text: "the site", to: "https://example.com/a" },
      { kind: "text", text: ", run " },
      { kind: "code", text: "x y" },
      { kind: "text", text: "." },
    ]);
  });
});

describe("findTopics", () => {
  it("finds the topics with every word, in any case", () => {
    expect(findTopics("OLLAMA slow").flatMap((g) => g.topics.map((t) => t.id))).toContain("ollama");
    expect(findTopics("no such words here")).toEqual([]);
    expect(findTopics(" ")).toEqual(GUIDE);
  });
});
