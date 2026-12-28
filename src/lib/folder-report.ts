/** What the check of the meeting folders found, in words. */

import type { SessionsDiagnostics } from "@/lib/api";
import { counted } from "@/lib/table-prefs";

export interface FolderReport {
  /** Null when all is well. */
  alert: "warning" | "info" | null;
  summary: string;
  /** Part of the answer was missing, so a number may be unknown. */
  partial: boolean;
  empty: boolean;
  folders: { path: string; found: string }[];
  primary: string;
  skipped: { path: string; reason: string }[];
  skippedMore: number;
}

const SHOWN = 8;
const FILES = ["file", "files"] as const;

/**
 * The backend promises every field, but one that is still starting up
 * can leave some out. A number that did not arrive is said to be
 * unknown: it must never read as "none".
 */
export function folderReport(d: Partial<SessionsDiagnostics>): FolderReport {
  const { total, visible_in_app: shown, skipped } = d;
  const partial = !Array.isArray(d.roots) || !Array.isArray(d.unreachable_roots)
    || !Array.isArray(d.skipped_detail)
    || [total, shown, skipped].some((n) => typeof n !== "number");
  const roots = d.roots ?? [];
  const errors = new Map((d.unreachable_roots ?? []).map((r) => [r.path, r.error]));
  const details = (d.skipped_detail ?? []).slice(0, SHOWN);
  // Not sent before 3.0.1, by a backend that is about to restart.
  const copies = d.copies ?? 0;
  const lost = errors.size > 0 || roots.some((r) => r.unreachable)
    || (skipped ?? 0) > 0 || (total ?? 0) - copies !== shown;
  const empty = shown === 0;
  const folders = counted(roots.length, ["folder", "folders"]);

  return {
    alert: partial || lost ? "warning" : empty ? "info" : null,
    summary: partial
      ? "The check of your meeting folders is incomplete"
      : empty ? `No meetings found in ${folders}`
        : `${counted(total ?? 0, FILES)} in ${folders}, ${shown} shown${copies
          ? `, ${counted(copies, ["is a copy", "are copies"])}` : ""}`,
    partial,
    empty,
    folders: roots.map((r) => {
      const error = errors.get(r.path);
      return {
        path: r.path,
        found: r.unreachable
          ? `could not be read${error ? ` (${error})` : ""}` : counted(r.session_files, FILES),
      };
    }),
    primary: d.primary_dir || "",
    skipped: details.map(({ path, reason }) => ({ path, reason })),
    skippedMore: Math.max(0, (skipped ?? 0) - details.length),
  };
}
