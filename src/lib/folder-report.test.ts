import { describe, expect, it } from "vitest";
import type { SessionsDiagnostics } from "./api";
import { folderReport } from "./folder-report";

const fine = {
  roots: [
    { path: "/rec", session_files: 2, unreachable: false },
    { path: "/old", session_files: 1, unreachable: false },
  ],
  total: 3, visible_in_app: 3, skipped: 0, skipped_detail: [], unreachable_roots: [],
  primary_dir: "/rec",
} as unknown as SessionsDiagnostics;

describe("the check of the meeting folders", () => {
  it("is quiet when every file is shown", () => {
    const r = folderReport(fine);
    expect(r.alert).toBeNull();
    expect(r.summary).toBe("3 files in 2 folders, 3 shown");
  });

  it("is quiet about a meeting that is in two folders", () => {
    const r = folderReport({ ...fine, total: 5, copies: 2 });
    expect(r.alert).toBeNull();
    expect(r.summary).toBe("5 files in 2 folders, 3 shown, 2 are copies");
    expect(folderReport({ ...fine, total: 6, copies: 2 }).alert).toBe("warning");
  });

  it("speaks up when a file is not shown, skipped, or out of reach", () => {
    expect(folderReport({ ...fine, visible_in_app: 1 }).alert).toBe("warning");
    const skipped = folderReport({
      ...fine, skipped: 12,
      skipped_detail: Array.from({ length: 12 }, (_, i) => ({ path: `/rec/${i}`, reason: "bad" })),
    } as unknown as SessionsDiagnostics);
    expect(skipped.alert).toBe("warning");
    expect([skipped.skipped.length, skipped.skippedMore]).toEqual([8, 4]);
    const away = folderReport({
      ...fine, roots: [{ path: "/nas", session_files: 0, unreachable: true }],
      unreachable_roots: [{ path: "/nas", error: "offline" }],
    } as unknown as SessionsDiagnostics);
    expect(away.alert).toBe("warning");
    expect(away.folders[0].found).toBe("could not be read (offline)");
  });

  it("does not raise an alarm about a new, empty folder", () => {
    const r = folderReport({ ...fine, total: 0, visible_in_app: 0 });
    expect(r).toMatchObject({ alert: "info", empty: true, summary: "No meetings found in 2 folders" });
  });

  it("never reads an answer that did not arrive as none", () => {
    const r = folderReport({ total: 5 });
    expect(r).toMatchObject({ alert: "warning", partial: true, empty: false, folders: [] });
    expect(r.summary).not.toMatch(/\d/);
  });
});
