import { expect, it } from "vitest";
import type { EngagementRecord, SessionSummary } from "@/lib/api";
import { clientsOf, isOver, lastRaised, projectsOf, said } from "./engagement";

const meeting = (client: string, project: string) => ({ client, project }) as SessionSummary;

it("names a client once, whatever the capitals", () => {
  const all = [meeting("Globex", "Pilot"), meeting("acme", "Phase 1"), meeting("Acme", "phase 1"), meeting("", "x"), meeting("ACME", "")];
  expect(clientsOf(all)).toEqual(["acme", "Globex"]);
  expect(projectsOf(all, "Acme")).toEqual(["Phase 1"]);
  expect(projectsOf(all, "Hooli")).toEqual([]);
});

it("says a status as words", () => {
  expect(said("at-risk")).toBe("At risk");
  expect(said("in_progress")).toBe("In progress");
  expect(said(null)).toBe("");
});

it("takes a fix that waits for its test for open work", () => {
  const record = (status: string) => ({ status, occurrences: [{ at: "2026-10-02" }, { at: "2026-12-01" }, { at: "2026-11-01" }] }) as EngagementRecord;
  expect(["open", "retest", "fixed", "deferred"].filter((s) => isOver(record(s)))).toEqual([]);
  expect(["met", "done", "answered", "closed"].filter((s) => !isOver(record(s)))).toEqual([]);
  expect(lastRaised(record("open"))).toBe("2026-12-01");
});
