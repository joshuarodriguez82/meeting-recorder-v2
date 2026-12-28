"use client";

import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Spinner from "@cloudscape-design/components/spinner";

/** Where the app writes its logs: data_root_dir() in src-tauri/src/lib.rs. */
function logFolder(): string {
  return navigator.userAgent.includes("Mac")
    ? "~/Library/Application Support/MeetingRecorder/"
    : "%LOCALAPPDATA%\\MeetingRecorder\\";
}

/** Until the backend answers. `seconds` is how long that has taken. */
export function StartScreen({ seconds, failed }: { seconds: number; failed: boolean }) {
  if (failed) {
    return (
      <main className="start-screen">
        <Alert
          type="error"
          header="The backend didn't start"
          action={<Button onClick={() => window.location.reload()}>Retry</Button>}
        >
          <SpaceBetween size="s">
            <div>
              It did not answer for {seconds} seconds. If it has finished
              starting since, Retry opens the app straight away.
            </div>
            <div>
              Otherwise, check whether another copy of Meeting Recorder is
              running, and look at the logs:
              <br />
              <Box variant="code">{logFolder()}backend.log</Box>
              <br />
              <Box variant="code">{logFolder()}rust.log</Box>
            </div>
          </SpaceBetween>
        </Alert>
      </main>
    );
  }
  return (
    <main className="start-screen">
      <Box textAlign="center">
        <SpaceBetween size="s">
          <Spinner size="large" />
          <Box>Starting backend…</Box>
          {seconds > 5 && (
            <Box variant="small">
              {seconds <= 30
                ? "Loading the speech models. This takes 10 to 30 seconds, and up to 3 minutes the first time after an install."
                : "Still starting. The first start can take a few minutes on a computer whose antivirus checks every file."}
              {" "}({seconds} seconds so far)
            </Box>
          )}
        </SpaceBetween>
      </Box>
    </main>
  );
}
