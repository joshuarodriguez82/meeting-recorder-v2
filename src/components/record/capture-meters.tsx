import Box from "@cloudscape-design/components/box";
import type { RecordingStatus } from "@/lib/api";
import { Status } from "@/components/common/status";

type State = RecordingStatus["mic_state"];

/** What a stream does. Silence is no fault: a muted microphone and a
 *  quiet room are normal. Only "dead" means nothing arrives at all. */
function stateText(state: State, missing: string) {
  switch (state) {
    case "flowing": return <Status type="success">Recording</Status>;
    case "silent": return <Status type="pending">Silent: quiet or muted</Status>;
    case "dead": return <Status type="error">No audio arrives</Status>;
    default: return <Status type="stopped">{missing}</Status>;
  }
}

function Meter({ label, level, state, missing }: {
  label: string;
  level: number | undefined;
  state: State;
  missing: string;
}) {
  const percent = Math.round(Math.max(0, Math.min(1, level || 0)) * 100);
  return (
    <div className="meter" data-state={state ?? "none"}>
      <Box fontWeight="bold">{label}</Box>
      {stateText(state, missing)}
      <div role="meter" aria-label={`${label} level`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <div style={{ inlineSize: `${percent}%` }} />
      </div>
    </div>
  );
}

/** Whether each side is really being recorded, at a glance. */
export function CaptureMeters({ status }: { status: RecordingStatus | null }) {
  return (
    <div className="meters">
      <Meter
        label="Microphone"
        level={status?.mic_level}
        state={status?.mic_state ?? null}
        missing="Waiting for audio"
      />
      <Meter
        label="System audio"
        level={status?.system_level}
        state={status?.system_state ?? null}
        missing="Not part of this recording"
      />
    </div>
  );
}
