"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type SessionsDiagnostics } from "@/lib/api";
import { folderReport } from "@/lib/folder-report";
import { toast } from "@/lib/notify";
import { CopyButton } from "@/components/common/copy-button";

/**
 * Where the app looks for meetings, and why the list has as many as it
 * has. One line when the files and the list agree, and the whole story
 * when they do not: a shorter list than expected looks like lost data,
 * so that stands above the list. The line goes below it.
 */
export function FolderCheck({ children }: { children: ReactNode }) {
  const [found, setFound] = useState<SessionsDiagnostics | null>(null);
  const [checking, setChecking] = useState(false);
  const check = useCallback(async () => {
    try {
      setFound(await api.getSessionsDiagnostics());
    } catch (e) {
      toast.error(`The meeting folders could not be checked: ${e instanceof Error ? e.message : e}`);
    }
  }, []);
  useEffect(() => { void Promise.resolve().then(check); }, [check]);

  if (!found) return <>{null}{children}</>;
  const r = folderReport(found);
  const again = (
    <Button
      loading={checking}
      onClick={async () => { setChecking(true); await check(); setChecking(false); }}
    >
      Check again
    </Button>
  );
  const details = (
    <SpaceBetween size="s">
      {r.partial && (
        <Box>
          The app may still be starting, or something failed on the way.
          What could be read is below. What is missing is unknown, not empty.
        </Box>
      )}
      <div>
        <Box variant="awsui-key-label">Folders</Box>
        <ul className="plain-list paths">
          {r.folders.map((f) => <li key={f.path}><code>{f.path}</code>: {f.found}</li>)}
          {!r.folders.length && <li>{r.partial ? "Unknown" : "None could be reached"}</li>}
        </ul>
        <Box variant="small" display="block">
          New meetings are saved in <code>{r.primary || "an unknown folder"}</code>
        </Box>
      </div>
      {(r.skipped.length > 0 || r.skippedMore > 0) && (
        <div>
          <Box variant="awsui-key-label">Skipped files</Box>
          <ul className="plain-list paths">
            {r.skipped.map((s) => <li key={s.path}><code>{s.path}</code>: {s.reason}</li>)}
            {r.skippedMore > 0 && <li>and {r.skippedMore} more</li>}
          </ul>
        </div>
      )}
      {r.empty && (
        <Box>
          Expected meetings here? Check the recordings folder in Settings,
          and that a synced archive folder has finished downloading.
        </Box>
      )}
    </SpaceBetween>
  );

  if (!r.alert) {
    return (
      <>
        {null}
        {children}
        <ExpandableSection variant="footer" headerText={r.summary}>
          <SpaceBetween size="s">{details}{again}</SpaceBetween>
        </ExpandableSection>
      </>
    );
  }
  return (
    <>
      <div className="above-table">
        <Alert
          type={r.alert}
          header={r.summary}
          action={(
            <SpaceBetween direction="horizontal" size="xs">
              <CopyButton text={JSON.stringify(found, null, 2)} label="Copy details" />
              {again}
            </SpaceBetween>
          )}
        >
          {r.partial || r.empty
            ? details : <ExpandableSection headerText="Details">{details}</ExpandableSection>}
        </Alert>
      </div>
      {children}
    </>
  );
}
