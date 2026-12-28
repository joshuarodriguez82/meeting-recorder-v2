import { describe, expect, it } from "vitest";
import { parseDecisions } from "./decisions";

const NOTES = `## Decision: Start with the billing queue
- **Decided**: The billing queue is migrated first.
- **Rationale**: It has the clearest call reasons.
- **Alternatives considered**: Starting with the smallest queue.
- **Owner**: Jane Doe
- **Impact:** Wave one can be measured in two weeks.

## Keep the recordings for 90 days
- **Decided**: Kept for 90 days.
`;

describe("decisions in a meeting's notes", () => {
  it("reads each one with its fields", () => {
    const [first, second] = parseDecisions(NOTES);
    expect(first).toEqual({
      title: "Start with the billing queue",
      decided: "The billing queue is migrated first.",
      rationale: "It has the clearest call reasons.",
      alternatives: "Starting with the smallest queue.",
      owner: "Jane Doe",
      impact: "Wave one can be measured in two weeks.",
      hashSource: "Start with the billing queue|The billing queue is migrated first.",
    });
    expect(second.title).toBe("Keep the recordings for 90 days");
    expect(second.owner).toBe("");
  });

  it("finds none when the notes say so, or there are none", () => {
    for (const t of ["No decisions were made in this meeting.", "", null, undefined]) {
      expect(parseDecisions(t)).toEqual([]);
    }
  });
});
