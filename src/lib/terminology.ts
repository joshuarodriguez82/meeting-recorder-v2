/** The words the transcriber should know, as the two boxes in Settings
 *  hold them: one to a line. */

import type { Terminology } from "./api";

export function termsText({ terms }: Terminology): string {
  return (terms ?? []).join("\n");
}

export function correctionsText({ corrections }: Terminology): string {
  return Object.entries(corrections ?? {}).map(([wrong, right]) => `${wrong} = ${right}`).join("\n");
}

/** Lines without both sides of the "=" are left out. */
export function readTerminology(terms: string, corrections: string): Terminology {
  const pairs = corrections.split("\n").flatMap((line) => {
    const at = line.indexOf("=");
    const wrong = line.slice(0, Math.max(at, 0)).trim().toLowerCase();
    const right = line.slice(at + 1).trim();
    return wrong && right ? [[wrong, right]] : [];
  });
  return {
    terms: terms.split("\n").map((t) => t.trim()).filter(Boolean),
    corrections: Object.fromEntries(pairs),
  };
}
