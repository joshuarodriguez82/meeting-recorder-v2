"use client";

import TopNavigation, {
  type TopNavigationProps,
} from "@cloudscape-design/components/top-navigation";
import { captureWarningShortLabel } from "@/lib/capture-warning";
import { clock, useElapsed } from "@/lib/elapsed";
import type { ThemeMode } from "@/lib/theme";

/** Room on the bar for what is being recorded, at the narrowest window. */
const MAX_SUBJECT = 32;

function shorten(text: string): string {
  return text.length > MAX_SUBJECT ? `${text.slice(0, MAX_SUBJECT - 1).trimEnd()}…` : text;
}

const MODES: { id: ThemeMode; text: string }[] = [
  { id: "light", text: "Light" },
  { id: "dark", text: "Dark" },
  { id: "system", text: "Same as the computer" },
];

export interface LiveRecording {
  startedAt: string | null;
  autoSubject: string | null;
  captureWarning: string | null;
  captureWarningCode: string | null;
}

/**
 * The bar on every screen.
 *
 * While a recording runs it shows how long, and has the button that stops
 * it: a recording that starts by itself has to be stoppable from wherever
 * the person happens to be. When the recording is losing audio it says
 * that instead of the time, because this is the one place that is always
 * in view.
 */
export function TopBar({ recording, stopping, mode, onStop, onNavigate, onMode }: {
  recording: LiveRecording | null;
  stopping: boolean;
  mode: ThemeMode;
  onStop: () => void;
  onNavigate: (id: string) => void;
  onMode: (mode: ThemeMode) => void;
}) {
  const elapsed = clock(useElapsed(recording?.startedAt ?? null));

  const utilities: TopNavigationProps.Utility[] = [];
  if (recording) {
    const warning = recording.captureWarning
      ? captureWarningShortLabel(recording.captureWarningCode)
      : null;
    const text = warning
      ? `${warning} (${elapsed})`
      : [`Recording ${elapsed}`, shorten(recording.autoSubject ?? "")].filter(Boolean).join(": ");
    utilities.push({
      type: "button",
      iconSvg: warning ? undefined : (
        <svg viewBox="0 0 16 16" aria-hidden focusable="false">
          <circle cx="8" cy="8" r="5" className="recording-dot" />
        </svg>
      ),
      iconName: warning ? "status-warning" : undefined,
      text,
      // With the warning in full. On screen it is on Record, which this
      // opens.
      ariaLabel: [text, recording.captureWarning].filter(Boolean).join(". "),
      disableUtilityCollapse: true,
      disableTextCollapse: true,
      onClick: () => onNavigate("record"),
    }, {
      type: "button",
      variant: "primary-button",
      text: stopping ? "Stopping…" : "Stop",
      ariaLabel: "Stop recording",
      disableUtilityCollapse: true,
      disableTextCollapse: true,
      // The bar's buttons cannot be disabled, so a second click while the
      // first is under way is dropped here.
      onClick: () => { if (!stopping) onStop(); },
    });
  }
  utilities.push({
    type: "menu-dropdown",
    iconName: "settings",
    ariaLabel: "Settings and appearance",
    title: "Settings and appearance",
    disableUtilityCollapse: true,
    items: [
      { id: "settings", text: "Settings" },
      { id: "help", text: "Usage Guide" },
      {
        text: "Appearance",
        items: MODES.map((m) => ({
          id: `mode-${m.id}`, text: m.text, itemType: "checkbox" as const, checked: mode === m.id,
        })),
      },
    ],
    onItemClick: ({ detail }) => {
      const picked = MODES.find((m) => detail.id === `mode-${m.id}`);
      if (picked) onMode(picked.id);
      else onNavigate(detail.id);
    },
  });

  return (
    <div id="top-bar">
      <TopNavigation
        identity={{
          href: "#record",
          title: "Meeting Recorder",
          onFollow: (e) => { e.preventDefault(); onNavigate("record"); },
        }}
        utilities={utilities}
      />
    </div>
  );
}
