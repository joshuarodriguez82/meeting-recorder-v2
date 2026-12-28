"use client";

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import FormField from "@cloudscape-design/components/form-field";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Toggle from "@cloudscape-design/components/toggle";
import { openSystemSettings, type AudioDevice } from "@/lib/api";
import { toast } from "@/lib/notify";
import type { Devices } from "./use-devices";

const option = (d: AudioDevice) => ({ value: String(d.index), label: d.name });

/** Where the sound comes from. */
export function DeviceFields({ devices }: { devices: Devices }) {
  const { mics, speakers, mic, speaker, roomMode, syncRisk } = devices;
  return (
    <SpaceBetween size="m">
      <ColumnLayout columns={2}>
        <FormField label="Microphone">
          <Select
            selectedOption={mic && option(mic)}
            options={mics.map(option)}
            onChange={({ detail }) => devices.chooseMic(Number(detail.selectedOption.value))}
            placeholder="Choose a microphone"
            empty="No microphone found"
          />
        </FormField>
        <FormField label="System audio">
          <Select
            selectedOption={roomMode ? null : speaker && option(speaker)}
            options={speakers.map(option)}
            onChange={({ detail }) => devices.chooseSpeaker(Number(detail.selectedOption.value))}
            placeholder={roomMode ? "Not recorded in conference room mode" : "Choose where the call plays"}
            empty="No speakers found"
            disabled={roomMode}
          />
        </FormField>
      </ColumnLayout>
      <Toggle
        checked={roomMode}
        onChange={({ detail }) => devices.setRoomMode(detail.checked)}
        description="Everyone is in one room and the microphone hears them all. System audio is not recorded."
      >
        Conference room mode
      </Toggle>
      {syncRisk && (
        <Alert
          type="warning"
          header="The two devices use different formats, so long recordings drift apart"
          action={(
            <Button
              onClick={() => openSystemSettings("sound").catch((e) =>
                toast.error(`Sound settings did not open: ${e instanceof Error ? e.message : e}`))}
            >
              Open Sound settings
            </Button>
          )}
        >
          {syncRisk.reason}
          {syncRisk.fix_hint && <Box padding={{ top: "xxs" }}>{syncRisk.fix_hint}</Box>}
        </Alert>
      )}
    </SpaceBetween>
  );
}
