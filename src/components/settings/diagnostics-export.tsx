"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, formatBytes, type DiagnosticsExport as Export } from "@/lib/api";
import { toast } from "@/lib/notify";
import { counted } from "@/lib/table-prefs";
import { Status } from "@/components/common/status";
import { useLoaded } from "@/lib/use-loaded";
import { CopyField } from "./fields";

/** One file to send with a bug report. What is in it is listed before it
 *  is made, and again after, then read from the file itself. */
export function DiagnosticsExport() {
  // An older backend has no list to give beforehand.
  const { data: preview } = useLoaded(api.getDiagnosticsExportPreview);
  const [made, setMade] = useState<Export | null>(null);
  const [busy, setBusy] = useState(false);
  const contents = made ?? preview;

  const run = async () => {
    setBusy(true);
    try {
      setMade(await api.exportDiagnostics());
    } catch (e) {
      toast.error(`Export failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };
  const show = async (path: string) => {
    try {
      await api.openFolder({ kind: "path", path: path.replace(/[\\/][^\\/]+$/, "") });
    } catch (e) {
      toast.error(`The folder did not open: ${e instanceof Error ? e.message : e}`);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Makes one zip with all a bug report needs: logs, versions, audio devices and your settings without the keys."
          actions={<Button loading={busy} iconName="download" onClick={() => void run()}>Export diagnostics</Button>}
        >
          Report a problem
        </Header>
      )}
    >
      <SpaceBetween size="m">
        <div aria-live="polite">
          {made && (
            <Status type="success">
              Wrote {made.filename} ({formatBytes(made.bytes)}, {counted(made.members.length, ["file", "files"])})
            </Status>
          )}
        </div>
        {made?.path && (
          <CopyField
            label="Saved to"
            value={made.path}
            actions={<Button onClick={() => void show(made.path)}>Show in folder</Button>}
          />
        )}
        {!!contents?.excluded?.length && (
          <div>
            <Box variant="awsui-key-label">Your privacy</Box>
            <ul className="plain-list">{contents.excluded.map((x) => <li key={x}>{x}</li>)}</ul>
          </div>
        )}
        {contents && (
          <ExpandableSection headerText={made ? "What this zip contains" : "What the zip will contain"}>
            <ul className="plain-list">
              {contents.members.map((m) => (
                <li key={m}>
                  <Box variant="code" display="inline">{m}</Box>
                  {contents.descriptions?.[m] ? `: ${contents.descriptions[m]}` : ""}
                </li>
              ))}
            </ul>
          </ExpandableSection>
        )}
      </SpaceBetween>
    </Container>
  );
}
