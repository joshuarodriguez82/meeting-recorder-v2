/** Numbers typed into a box that has limits. */

export interface Limits { min: number; max: number }

/** What was typed, when it is a whole number within the limits. "1" on
 *  the way to "15" is not, where 15 is the least. */
export function typedNumber(text: string, { min, max }: Limits): number | null {
  const n = Number(text);
  return text.trim() && Number.isInteger(n) && n >= min && n <= max ? n : null;
}

/** What the box holds once it is left: the nearest number allowed, or
 *  what was there before for an empty one. */
export function settledNumber(text: string, before: number, { min, max }: Limits): number {
  const n = Math.round(Number(text));
  return text.trim() && Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : before;
}
