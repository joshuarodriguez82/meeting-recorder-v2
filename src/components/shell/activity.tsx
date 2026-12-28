"use client";

/**
 * What the app is working on, and what it has done since it opened.
 *
 * The status sits above the menu, so it is in view from every screen. It
 * opens the Activity panel, which has the stages of the current run and
 * the history, for whoever was elsewhere when something finished.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Drawer from "@cloudscape-design/components/drawer";
import Header from "@cloudscape-design/components/header";
import Icon from "@cloudscape-design/components/icon";
import Link from "@cloudscape-design/components/link";
import ProgressBar from "@cloudscape-design/components/progress-bar";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";
import StatusIndicator, {
  type StatusIndicatorProps,
} from "@cloudscape-design/components/status-indicator";
import {
  appendEvent, newestId, relativeTime, stepLabel, unreadCount,
  type ActivityEvent, type ActivityKind, type PipelinePayload, type PipelineStage,
} from "@/lib/activity-log";

const STAGE: Record<PipelineStage["state"], StatusIndicatorProps.Type> = {
  pending: "pending", active: "in-progress", done: "success", failed: "error",
};
const EVENT: Record<ActivityKind, StatusIndicatorProps.Type> = {
  progress: "in-progress", success: "success", error: "error", info: "info",
};

export interface Activity {
  events: ActivityEvent[];
  unread: number;
  headline: string;
  error: string | null;
  busy: boolean;
  percent: number;
  /** "Step 2 of 3", or null. */
  step: string | null;
  stages: PipelineStage[];
  open: boolean;
  setOpen: (open: boolean) => void;
  clear: () => void;
}

export function useActivity({ pipeline, statusText, busy }: {
  pipeline: PipelinePayload | null;
  /** For a backend that sends no `pipeline`. */
  statusText: string;
  /** True while the backend is really working. */
  busy: boolean;
}): Activity {
  const [events, setEvents] = useState<ActivityEvent[]>([]);
  const [lastSeen, setLastSeen] = useState(0);
  const [open, setOpenState] = useState(false);
  const lastKey = useRef("");

  const headline = pipeline?.label || statusText;
  const error = pipeline?.error || null;
  const done = !!pipeline?.done;

  // Keyed, so that a poll which says nothing new changes nothing.
  useEffect(() => {
    const kind: ActivityKind = error ? "error"
      : busy ? "progress"
        : done ? "success" : "info";
    const text = error || headline;
    const key = `${kind}|${text}`;
    if (!text || key === lastKey.current) return;
    lastKey.current = key;
    setEvents((prev) => appendEvent(prev, { kind, text, at: Date.now() }));
  }, [headline, error, busy, done]);

  return {
    events,
    // What arrives while the panel is open has been seen.
    unread: open ? 0 : unreadCount(events, lastSeen),
    headline,
    error,
    busy,
    percent: pipeline?.percent ?? 0,
    step: stepLabel(pipeline),
    stages: pipeline?.stages ?? [],
    open,
    setOpen(next) {
      setOpenState(next);
      setLastSeen(newestId(events));
    },
    clear() {
      setEvents([]);
      // Ids start again from 1 on an empty log.
      setLastSeen(0);
      lastKey.current = "";
    },
  };
}

/** The current state, above the menu. Nothing until something happens. */
export function ActivityStatus({ activity, compact }: {
  activity: Activity;
  /** An icon that says the rest when asked, for the narrow menu. */
  compact: boolean;
}) {
  const { headline, error, busy, percent, step, unread, setOpen } = activity;
  if (!headline && !error) return null;
  if (compact) {
    const says = [error || headline, busy && !error ? step : null].filter(Boolean).join(", ");
    return (
      <span title={says}>
        <Link
          variant="secondary"
          ariaLabel={says}
          onFollow={(e) => { e.preventDefault(); setOpen(true); }}
        >
          {error
            ? <Icon name="status-negative" variant="error" />
            : busy ? <Spinner /> : <Icon name="status-positive" variant="success" />}
        </Link>
      </span>
    );
  }
  return (
    <SpaceBetween size="xxs">
      <StatusIndicator type={error ? "error" : busy ? "in-progress" : "success"}>
        <Link
          variant="secondary"
          onFollow={(e) => { e.preventDefault(); setOpen(true); }}
        >
          {error || headline}
        </Link>
      </StatusIndicator>
      {busy && !error && (
        <ProgressBar
          value={percent}
          ariaLabel={headline}
          additionalInfo={step ?? undefined}
        />
      )}
      {!busy && unread > 0 && (
        <Box variant="small">{unread} new in Activity</Box>
      )}
    </SpaceBetween>
  );
}

/** The panel: the stages of the current run, then the history. */
export function ActivityPanel({ activity }: { activity: Activity }) {
  const { events, stages, headline, error, busy, clear } = activity;
  // Relative times go stale while the panel is open.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);
  const showStages = useMemo(
    () => busy || !!error || stages.some((s) => s.state !== "pending"),
    [busy, error, stages]);

  return (
    <Drawer header={<h2>Activity</h2>}>
      <SpaceBetween size="l">
        {showStages && (
          <SpaceBetween size="xs">
            <Header variant="h3">
              {busy ? "Processing a meeting" : error ? "The last run did not finish" : "Last run"}
            </Header>
            {stages.map((s) => (
              <div key={s.key}>
                <StatusIndicator type={STAGE[s.state]}>{s.label}</StatusIndicator>
              </div>
            ))}
            {!stages.length && headline && <Box>{headline}</Box>}
            {error && <Box color="text-status-error">{error}</Box>}
          </SpaceBetween>
        )}
        <SpaceBetween size="xs">
          <Header
            variant="h3"
            actions={events.length > 0 && <Button onClick={clear}>Clear</Button>}
          >
            History
          </Header>
          {!events.length && (
            <Box color="text-body-secondary">Nothing since the app opened.</Box>
          )}
          {events.map((e) => (
            <div key={e.id}>
              <StatusIndicator type={EVENT[e.kind]}>{e.text}</StatusIndicator>
              <Box variant="small" display="block" padding={{ left: "l" }}>
                <time dateTime={new Date(e.at).toISOString()} title={new Date(e.at).toLocaleString()}>
                  {relativeTime(e.at, now)}
                </time>
                {e.repeats > 1 && `, ${e.repeats} times`}
                {e.detail && `, ${e.detail}`}
              </Box>
            </div>
          ))}
        </SpaceBetween>
      </SpaceBetween>
    </Drawer>
  );
}
