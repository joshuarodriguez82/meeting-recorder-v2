import { clock } from "./elapsed";

/** Text with a `[mm:ss] ` stamp inserted at the caret, and where the
 *  caret should go after it. A stamp goes at the start of a line. */
export function insertStamp(
  text: string, caret: number, seconds: number,
): { text: string; caret: number } {
  const at = Math.min(Math.max(0, caret), text.length);
  const before = text.slice(0, at);
  const lead = before && !before.endsWith("\n") ? "\n" : "";
  const stamp = `${lead}[${clock(seconds)}] `;
  return { text: before + stamp + text.slice(at), caret: at + stamp.length };
}
