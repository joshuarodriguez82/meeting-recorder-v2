import { describe, expect, it } from "vitest";
import { changedDetails, mergeDetails } from "./session-details";

const session = {
  display_name: "Kickoff", client: "Acme", project: "Phase 2", template: "Discovery",
};
const lastMeeting = {
  display_name: "Weekly", client: "Globex", project: "Rollout", template: "General",
};

describe("details of a running recording", () => {
  it("takes the session's own, not what the last meeting left", () => {
    const form = mergeDetails(lastMeeting, lastMeeting, session);
    expect(form).toEqual(session);
    expect(changedDetails(session, form)).toBeNull();
  });

  it("keeps an edit made before they arrived, and saves only that", () => {
    const form = mergeDetails(
      lastMeeting, { ...lastMeeting, display_name: "Kickoff, part 1" }, session);
    expect(form).toEqual({ ...session, display_name: "Kickoff, part 1" });
    expect(changedDetails(session, form)).toEqual({ display_name: "Kickoff, part 1" });
  });

  it("does not pair a newly picked client with the session's project", () => {
    const form = mergeDetails(
      { ...lastMeeting, project: "" }, { ...lastMeeting, client: "Initech", project: "" }, session);
    expect(form.client).toBe("Initech");
    expect(form.project).toBe("");
  });

  it("can empty a client or project, but not the name or template", () => {
    expect(changedDetails(session, { display_name: " ", client: "", project: "", template: "" }))
      .toEqual({ client: "", project: "" });
  });
});
