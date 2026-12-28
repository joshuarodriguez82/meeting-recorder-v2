/** Which columns of a table have room, and which move under the name. */

import type { ReactNode } from "react";
import type { TableProps } from "@cloudscape-design/components/table";

export type Column<T> = TableProps.ColumnDefinition<T> & {
  /** Goes last when there is no room: 1 after the others, 2 after those. */
  rank?: number;
  /** Never moves. The name and the actions never do either. */
  stays?: boolean;
  /** What stands under the name instead of the cell, "" for nothing. */
  brief?: (item: T) => ReactNode;
  /** Never cut short: what it says is nowhere else in full. */
  whole?: boolean;
};

/** Enough for "12/28/2026", or a short word and the arrow that sorts. */
const LEAST = 120;

/** The least a column needs. */
export const roomFor = <T>(c: Column<T>): number => Number(c.width ?? c.minWidth ?? LEAST);

/**
 * A table as wide as its columns want runs off the page, and what is at
 * its end cannot be seen. The least important columns move under the
 * name until the rest fit: the lowest rank first, from the right.
 */
export function fitColumns<T>(columns: Column<T>[], width: number | null): {
  shown: Column<T>[]; moved: Column<T>[];
} {
  const shown = [...columns];
  if (width === null) return { shown, moved: [] };
  const moved = new Set<Column<T>>();
  const movable = columns
    .map((c, at) => ({ c, at }))
    .filter(({ c }) => !c.isRowHeader && !c.stays && c.id !== "actions")
    .sort((a, b) => (a.c.rank ?? 0) - (b.c.rank ?? 0) || b.at - a.at);
  let needed = columns.reduce((sum, c) => sum + roomFor(c), 0);
  for (const { c } of movable) {
    if (needed <= width) break;
    moved.add(c);
    needed -= roomFor(c);
  }
  // With nothing left to move, the name gets what there is.
  const short = needed - width;
  return {
    shown: shown.filter((c) => !moved.has(c)).map((c) => (short > 0 && c.isRowHeader
      ? { ...c, width: undefined, minWidth: Math.max(LEAST, roomFor(c) - short) } : c)),
    moved: columns.filter((c) => moved.has(c)),
  };
}
