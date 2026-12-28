import type { HubProgress, SessionSummary } from "./api";

const meetings = (n: number) => `${n} meeting${n === 1 ? "" : "s"}`;

/** Whether "Send past meetings" is still at it. */
export function hubSending(p: HubProgress | null): boolean {
  return !!p?.total && !p.finished_at;
}

export interface HubProgressView {
  title: string;
  /** Of the meetings looked at so far, sent or not. */
  percent: number;
  /** What did not arrive, meetings with the same reason together. */
  problems: { reason: string; meetings: string[] }[];
}

/** What the card says of a run. Null when there was none. */
export function describeHubProgress(
  p: HubProgress, sessions: SessionSummary[],
): HubProgressView | null {
  if (!p.total) return null;
  const through = p.sent + p.failed.length;
  const names = new Map(sessions.map((s) => [s.session_id, s.display_name]));
  const byReason = new Map<string, string[]>();
  for (const f of p.failed) {
    byReason.set(f.reason, [
      ...(byReason.get(f.reason) ?? []), names.get(f.session_id) || f.session_id]);
  }
  const waiting = p.waiting
    ? ` The hub could not be reached for ${p.waiting}: tried again shortly.` : "";
  return {
    title: hubSending(p)
      ? `Sending: ${through} of ${meetings(p.total)} done.${waiting} Keep the app open.`
      : `Finished ${new Date(p.finished_at ?? "").toLocaleString()}: ${p.sent} of `
        + `${meetings(p.total)} done. A record edited or deleted on the hub is `
        + "left as it is.",
    percent: Math.round((100 * through) / p.total),
    problems: [...byReason].map(([reason, of]) => ({ reason, meetings: of })),
  };
}
