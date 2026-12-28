import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { StatusIndicatorProps } from "@cloudscape-design/components/status-indicator";
import { Status } from "@/components/common/status";
import type { CalendarState } from "./use-calendar";
import type { Devices } from "./use-devices";

interface Row {
  title: string;
  type: StatusIndicatorProps.Type;
  detail: string;
  /** What to do about it, when it is not fine. */
  hint?: string;
}

function micRow({ mic, micCheck }: Devices): Row {
  const title = "Microphone";
  if (!mic) {
    return { title, type: "error", detail: "None chosen", hint: "Choose a microphone above." };
  }
  if (micCheck === "checking") return { title, type: "loading", detail: "Checking that it opens" };
  // In the driver's own words: "try another one" and "reinstall Windows"
  // are different answers.
  const said = micCheck && [micCheck.message, micCheck.detail].filter(Boolean).join(" ");
  if (micCheck && !micCheck.ok) {
    return {
      title, type: "error", detail: said || "It did not open",
      hint: "Try another microphone, or close the app that is using this one.",
    };
  }
  return { title, type: "success", detail: said || mic.name };
}

function systemRow({ roomMode, speaker }: Devices): Row {
  const title = "System audio";
  if (roomMode) return { title, type: "success", detail: "Not needed in conference room mode" };
  if (speaker) return { title, type: "success", detail: speaker.name };
  return {
    title, type: "warning", detail: "None chosen",
    hint: "Only your microphone would be recorded, not the other side of the call.",
  };
}

function calendarRow(state: CalendarState | null): Row {
  const title = "Calendar";
  if (!state) return { title, type: "loading", detail: "Checking" };
  if (!state.available) {
    return {
      title, type: "info", detail: "Not connected",
      hint: [state.reason, "Recording works without one."].filter(Boolean).join(" "),
    };
  }
  // Which one answered: a calendar that stopped working goes unnoticed
  // while the other one carries on alone.
  const [only, more] = state.sources_answering ?? [];
  const from = !only || more ? "" : only === "extension" ? " (Chrome extension)" : " (this computer)";
  return { title, type: "success", detail: `Connected${from}` };
}

function Rows({ rows }: { rows: Row[] }) {
  return (
    <SpaceBetween size="xs">
      {rows.map((r) => (
        <div key={r.title}>
          <Status type={r.type}>{r.title}: {r.detail}</Status>
          {r.hint && r.type !== "success" && <Box variant="small" display="block">{r.hint}</Box>}
        </div>
      ))}
    </SpaceBetween>
  );
}

/**
 * Whether a recording would work, before a meeting depends on it. Only a
 * microphone and the backend are needed. Folded away when all is well,
 * and never when it is not.
 */
export function Readiness({ devices, reachable, calendar }: {
  devices: Devices;
  reachable: boolean;
  calendar: CalendarState | null;
}) {
  const mic = micRow(devices);
  const rows: Row[] = [mic, systemRow(devices), reachable
    ? { title: "Backend", type: "success", detail: "Connected" }
    : {
      title: "Backend", type: "error", detail: "Not answering",
      hint: "The app restarts it by itself. This clears within seconds.",
    }, calendarRow(calendar)];
  if (mic.type === "error" || !reachable) {
    return <Alert type="error" header="Not ready to record"><Rows rows={rows} /></Alert>;
  }
  return (
    <ExpandableSection headerText={<Status type="success">Ready to record</Status>}>
      <Rows rows={rows} />
    </ExpandableSection>
  );
}
