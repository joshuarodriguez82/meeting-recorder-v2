import { describe, expect, it } from "vitest";
import { NAV_GROUPS, NAV_SUPPORT, navView, resolveNav, TODAY } from "./nav";

const ids = [TODAY, ...NAV_GROUPS.flatMap((g) => g.views), ...NAV_SUPPORT]
  .map((v) => v.id);

describe("the menu", () => {
  it("lists every view once", () => {
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).toEqual(expect.arrayContaining([
      "today", "record", "sessions", "follow-ups", "commitments", "decisions",
      "knowledge-base", "clients", "engagements", "insights", "prep-brief",
      "settings", "help",
    ]));
  });

  it("gives every view an icon, or the collapsed menu would hide it", () => {
    for (const id of ids) expect(navView(id)?.icon, id).toBeTruthy();
  });

  it("sends retired ids to what replaced them", () => {
    expect(resolveNav("qa")).toBe("knowledge-base");
    expect(navView("search")?.id).toBe("knowledge-base");
    expect(resolveNav("record")).toBe("record");
  });
});
