import { describe, expect, it } from "vitest";
import { clientRows, meetingsOf, skipGroups } from "./client-roster";

const m = (client: string, over = {}) =>
  ({ client, project: "", duration_s: 60, started_at: "2026-03-01T09:00:00", ...over });

describe("clientRows", () => {
  it("counts what is filed under each, whatever the spelling", () => {
    expect(clientRows([
      m("ZORG", { project: "Pilot" }), m("Zorg ", { project: "Rollout", started_at: "2026-03-05T09:00:00" }),
      m("Acme"), m(""),
    ], [])).toEqual([
      { name: "Acme", meetings: 1, projects: 0, seconds: 60, latest: "2026-03-01T09:00:00" },
      { name: "Zorg", meetings: 2, projects: 2, seconds: 120, latest: "2026-03-05T09:00:00" },
    ]);
  });
  it("adds a client without meetings once", () => {
    expect(clientRows([m("Acme")], ["acme", "Hooli", ""]).map((r) => [r.name, r.meetings]))
      .toEqual([["Acme", 1], ["Hooli", 0]]);
  });
});

it("finds a client's meetings as the backend does", () => {
  expect(meetingsOf("acme", [m("Acme"), m(" ACME"), m("Acme Labs")])).toHaveLength(2);
});

it("groups files by why they were left out", () => {
  expect(skipGroups([
    { file: "a.png", reason: "not a text document", expected: true },
    { file: "b.docx", reason: "missing", expected: false },
    { file: "c.docx", reason: "missing", expected: false },
  ])).toEqual([
    { reason: "missing", expected: false, files: ["b.docx", "c.docx"] },
    { reason: "not a text document", expected: true, files: ["a.png"] },
  ]);
});
