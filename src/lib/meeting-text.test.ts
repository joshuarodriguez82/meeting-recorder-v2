import { describe, expect, it } from "vitest";
import { boldParts, parseMeetingText } from "./meeting-text";

describe("a meeting's text", () => {
  it("reads headings, bullets by depth, and check boxes", () => {
    expect(parseMeetingText([
      "## **Action items**",
      "- [ ] **[Jane Doe]**: Send the export",
      "  - by Friday",
      "- [x] Book the room",
      "1. First",
      "Closing words.",
      "---",
    ].join("\n"))).toEqual([
      { kind: "heading", text: "Action items" },
      { kind: "bullet", text: "**[Jane Doe]**: Send the export", depth: 0, done: false },
      { kind: "bullet", text: "by Friday", depth: 1 },
      { kind: "bullet", text: "Book the room", depth: 0, done: true },
      { kind: "bullet", text: "First", depth: 0, number: 1 },
      { kind: "text", text: "Closing words." },
    ]);
  });

  it("keeps the numbers of a list, also when something stands between", () => {
    expect(parseMeetingText("2. Second\n\nA note.\n3) Third\n2026. A year")).toEqual([
      { kind: "bullet", text: "Second", depth: 0, number: 2 },
      { kind: "text", text: "A note." },
      { kind: "bullet", text: "Third", depth: 0, number: 3 },
      { kind: "text", text: "2026. A year" },
    ]);
  });

  it("reads a table, and leaves a lone row of bars as text", () => {
    expect(parseMeetingText("| Owner | Task |\n|---|:--|\n| Jane | Export \\| import |\nAfter")).toEqual([
      { kind: "table", header: ["Owner", "Task"], rows: [["Jane", "Export | import"]] },
      { kind: "text", text: "After" },
    ]);
    expect(parseMeetingText("| not a table |")).toEqual([
      { kind: "text", text: "| not a table |" },
    ]);
  });

  it("keeps a line that only looks like markup", () => {
    expect(parseMeetingText("#hashtag\n-5 degrees\n**unclosed")).toEqual([
      { kind: "text", text: "#hashtag" },
      { kind: "text", text: "-5 degrees" },
      { kind: "text", text: "**unclosed" },
    ]);
    expect(parseMeetingText(null)).toEqual([]);
  });

  it("splits out what is bold", () => {
    expect(boldParts("**[Jane]**: send **now** ok")).toEqual([
      { text: "[Jane]", bold: true }, { text: ": send ", bold: false },
      { text: "now", bold: true }, { text: " ok", bold: false },
    ]);
    expect(boldParts("a ** b")).toEqual([{ text: "a ** b", bold: false }]);
  });
});
