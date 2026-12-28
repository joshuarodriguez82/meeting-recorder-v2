"use client";

import type { HubProgress, SessionSummary } from "@/lib/api";
import { describeHubProgress } from "@/lib/hub-progress";

const SHOWN = 5;

/** How far "Send past meetings" has got, and what did not arrive. */
export function HubSendProgress({ progress, sessions }: {
  progress: HubProgress;
  sessions: SessionSummary[];
}) {
  const view = describeHubProgress(progress, sessions);
  if (!view) return null;
  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      <p role="status">{view.title}</p>
      <div
        role="progressbar"
        aria-label="Meetings sent to the Context Hub"
        aria-valuenow={view.percent}
        aria-valuemin={0}
        aria-valuemax={100}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div
          className="h-full bg-primary transition-[width]"
          style={{ width: `${view.percent}%` }}
        />
      </div>
      {view.problems.map(({ reason, meetings }) => (
        <div key={reason} className="text-destructive">
          <p>
            {meetings.length} not sent or not complete: {reason}
          </p>
          <ul className="list-disc pl-5 text-muted-foreground">
            {meetings.slice(0, SHOWN).map((name, i) => <li key={i}>{name}</li>)}
            {meetings.length > SHOWN && <li>and {meetings.length - SHOWN} more</li>}
          </ul>
        </div>
      ))}
    </div>
  );
}
