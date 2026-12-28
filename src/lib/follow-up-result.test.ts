import { describe, expect, it } from "vitest";
import { followUpNotice, type FollowUpResult } from "./follow-up-result";

const result = (over: Partial<FollowUpResult>): FollowUpResult => ({
  ok: true, drafts_created: 0, state: "ok", source: "action_items", message: "",
  owners: 0, addressed: 0, unaddressed: 0, unverified: 0, location: "", account: "",
  artifact: "draft", compose_links: [], ...over,
});
const link = {
  owner: "Jane", display_name: "Jane Doe", address: "", subject: "", body: "",
  url: "https://example.com", truncated: false, addressed: false,
};

describe("the result of drafting follow-ups", () => {
  it("is a success only when every draft can be sent", () => {
    expect(followUpNotice(result({ drafts_created: 1 }))).toEqual({
      kind: "success", title: "1 Outlook draft created",
      description: "Check your Drafts folder in Classic Outlook.",
    });
    expect(followUpNotice(result({ drafts_created: 10, unaddressed: 9, message: "In Drafts." })))
      .toEqual({
        kind: "warning", title: "10 drafts created, 9 need a recipient", description: "In Drafts.",
      });
  });

  it("never calls a compose link a draft", () => {
    const n = followUpNotice(result({
      artifact: "compose_link", compose_links: [link, link], unaddressed: 1, message: "Not saved.",
    }));
    expect(n).toEqual({
      kind: "warning", title: "2 follow-up emails ready to open, 1 needs a recipient",
      description: "Not saved.",
    });
  });

  it("says why there is nothing", () => {
    expect(followUpNotice(result({ state: "generic_owners_only" })).title)
      .toBe("No individual owners to write to");
    expect(followUpNotice(result({ state: "new" })).title).toBe("No follow-up drafts created");
    expect(followUpNotice(result({ artifact: "compose_link", state: "new" })).title)
      .toBe("No follow-up emails prepared");
  });
});
