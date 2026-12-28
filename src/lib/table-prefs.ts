/** How many rows each table shows, remembered per table on this device. */

export const PAGE_SIZES = [10, 25, 50, 100] as const;
export const DEFAULT_PAGE_SIZE = 25;

const key = (table: string) => `mr-table-${table}`;

/** What is stored, or the default when it is missing or not one of ours. */
export function parsePageSize(raw: string | null | undefined): number {
  const n = Number(raw);
  return (PAGE_SIZES as readonly number[]).includes(n) ? n : DEFAULT_PAGE_SIZE;
}

export function loadPageSize(table: string): number {
  try {
    return parsePageSize(localStorage.getItem(key(table)));
  } catch {
    return DEFAULT_PAGE_SIZE;
  }
}

export function savePageSize(table: string, size: number): void {
  try {
    localStorage.setItem(key(table), String(size));
  } catch {
    // Storage blocked: it still applies until the app closes.
  }
}

/** "1 decision", "12 decisions". */
export function counted(n: number, [one, many]: readonly [string, string]): string {
  return `${n} ${n === 1 ? one : many}`;
}
