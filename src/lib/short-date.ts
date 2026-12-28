/** "Dec 28, 10:00 AM", with the year when it is not this one. "-" for none. */
export function shortDate(iso: string | null | undefined, now = new Date(), locale?: string): string {
  const at = new Date(iso ?? "");
  if (Number.isNaN(at.getTime())) return "-";
  return at.toLocaleString(locale, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

/** "today", "1 day ago", "9 days ago", by whole days of 24 hours. */
export function daysAgo(iso: string, now = new Date()): string {
  const days = Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  return days === 1 ? "1 day ago" : `${days} days ago`;
}
