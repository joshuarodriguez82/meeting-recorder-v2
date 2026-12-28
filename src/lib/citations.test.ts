import { describe, expect, it } from "vitest";
import { citedParts } from "./citations";

describe("sources in a brief", () => {
  it("tells a meeting from a document from plain brackets", () => {
    expect(citedParts("June [ab12CD], per [DOC: Acme SOW.docx ]. [Owner] signs.", new Set(["ab12CD"])))
      .toEqual([
        { kind: "text", text: "June " },
        { kind: "meeting", id: "ab12CD" },
        { kind: "text", text: ", per " },
        { kind: "document", name: "Acme SOW.docx" },
        { kind: "text", text: ". [Owner] signs." },
      ]);
    expect(citedParts("[ab12CD @ 01:01]", new Set(["ab12CD"]))).toEqual([{ kind: "meeting", id: "ab12CD", at: "01:01" }]);
    expect(citedParts("Nothing here", new Set())).toEqual([{ kind: "text", text: "Nothing here" }]);
  });
});
