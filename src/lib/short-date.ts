/** "Dec 28, 10:00 AM", with the year when it is not this one. "-" for none. */
export function shortDate(iso: string | null | undefined, now = new Date(), locale?: string): string {
  const at = new Date(iso ?? "");
  if (Number.isNaN(at.getTime())) return "-";
  const day = at.toLocaleDateString(locale, {
    month: "short", day: "numeric",
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
  // Asked for together, some browsers put "at" between them.
  const time = at.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  // "PM" stays with its time when the line is short.
  return `${day}, ${time.replace(/\s/g, "\u00a0")}`;
}

/** "today", "1 day ago", "9 days ago", by whole days of 24 hours. */
export function daysAgo(iso: string, now = new Date()): string {
  const days = Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

/** "2026-10-05" as that day here. `new Date` reads it as midnight in
 *  London, which is the day before in America. "" for none. */
export function calendarDay(iso: string | null | undefined, locale?: string): string {
  const [, y, m, d] = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "") ?? [];
  if (!y) return "";
  return new Date(Number(y), Number(m) - 1, Number(d)).toLocaleDateString(locale);
}
