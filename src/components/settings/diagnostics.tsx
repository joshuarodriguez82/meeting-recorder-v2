"use client";

import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type Diagnostics as Health } from "@/lib/api";
import { daysAgo } from "@/lib/short-date";
import { CopyButton } from "@/components/common/copy-button";
import { Status } from "@/components/common/status";
import { useLoaded } from "@/lib/use-loaded";

const STATE = { ok: "success", warn: "warning", error: "error" } as const;

/** Whether everything works that would otherwise fail without a word. */
export function Diagnostics() {
  const { data, error, loading, again } = useLoaded(api.getDiagnostics);
  const checks = Array.isArray(data?.checks) ? data.checks : null;
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Checks the AI model, the microphone, system audio and the recordings folder."
          actions={<Button iconName="refresh" loading={loading} onClick={() => void again()}>Refresh</Button>}
        >
          Diagnostics
        </Header>
      )}
    >
      <SpaceBetween size="m">
        {!!error && (
          <Status type="error">
            The checks did not run: {error instanceof Error ? error.message : String(error)}
          </Status>
        )}
        {!data && !error && <Status type="loading">Checking</Status>}
        {data && !checks && <Status type="warning">The answer was not complete. Refresh to try again.</Status>}
        {checks && (
          <SpaceBetween size="xs">
            {checks.map((c) => (
              <div key={c.id}>
                <Status type={STATE[c.status as keyof typeof STATE] ?? "stopped"}>{c.label}</Status>
                {c.detail && <Box color="text-body-secondary"><span className="path">{c.detail}</span></Box>}
              </div>
            ))}
          </SpaceBetween>
        )}
        {data && (
          <ExpandableSection headerText="Recent backend log">
            <Log text={data.log_tail || "The log is empty."} label="Copy log" />
          </ExpandableSection>
        )}
        {data && <Crash health={data} />}
      </SpaceBetween>
    </Container>
  );
}

function Log({ text, label }: { text: string; label: string }) {
  return (
    <SpaceBetween size="xs">
      <CopyButton text={text} label={label} />
      <pre className="log">{text}</pre>
    </SpaceBetween>
  );
}

/** What was written when the backend itself broke down. The file is never
 *  emptied, so only a crash of the last days is a warning. */
function Crash({ health }: { health: Health }) {
  const text = (health.crash_tail ?? "").trim();
  if (!text) return null;
  const at = health.last_crash_at;
  return (
    <SpaceBetween size="xs">
      {health.crash_is_recent ? (
        <Status type="warning">The backend crashed recently</Status>
      ) : (
        <Status type="info">The backend has crashed before, but not lately</Status>
      )}
      <Box color="text-body-secondary">
        {at && `Last crash: ${new Date(at).toLocaleString()} (${daysAgo(at)}). `}
        {health.crash_is_recent && "The crash log says where it broke down. Send it with a bug report."}
      </Box>
      <ExpandableSection headerText="Crash log">
        <Log text={text} label="Copy crash log" />
      </ExpandableSection>
    </SpaceBetween>
  );
}
