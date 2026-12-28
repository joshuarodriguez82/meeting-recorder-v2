/** "Dec 28, 10:00 AM", with the year when it is not this one. "-" for none. */
export function shortDate(iso: string | null | undefined, now = new Date(), locale?: string): string {
  const at = new Date(iso ?? "");
  if (Number.isNaN(at.getTime())) return "-";
  return at.toLocaleString(locale, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}
