import { describe, expect, it } from "vitest";
import { latestProject, suggestClient } from "./suggest-client";

const met = (client: string, attendees: string[], project = "", started_at = "2026-01-01") =>
  ({ client, attendees, project, started_at });
const me = "me@initech.example";

describe("the client of a calendar meeting", () => {
  it("is the one whose meetings had the same company", () => {
    const past = [
      met("Acme", [me, "jane@acme.example"]), met("Acme", [me, "john@acme.example"]),
      met("Globex", [me, "sam@globex.example"]),
    ];
    expect(suggestClient([me, "new@ACME.example"], past)).toBe("Acme");
  });

  it("is not guessed from the user's own company, a tie, or nothing", () => {
    const past = [met("Acme", [me, "a@shared.example"]), met("Globex", [me, "b@shared.example"]),
      met("", [me])];
    expect(suggestClient([me], past)).toBeNull();
    expect(suggestClient(["x@shared.example"], past)).toBeNull();
    expect(suggestClient(["Roe, Jane"], past)).toBeNull();
    expect(suggestClient([], past)).toBeNull();
  });

  it("brings the project of its latest meeting", () => {
    const past = [met("Acme", [], "Pilot", "2026-02-01"), met("Acme", [], "", "2026-03-01"),
      met("Acme", [], "Old", "2025-02-01")];
    expect(latestProject("Acme", past)).toBe("Pilot");
    expect(latestProject("Zorg", past)).toBe("");
  });
});
