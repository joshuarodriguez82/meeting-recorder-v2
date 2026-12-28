"use client";

import { useCallback, useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { toast } from "@/lib/notify";
import { checkForUpdate, downloadUpdate } from "@/lib/updater";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";

type Check = Awaited<ReturnType<typeof checkForUpdate>>;

/** Which version this is, and whether there is a newer one. */
export function AppUpdates() {
  const [check, setCheck] = useState<Check | null>(null);
  const [checking, setChecking] = useState(true);
  const look = useCallback(() => checkForUpdate().then((c) => {
    setCheck(c);
    setChecking(false);
  }), []);
  useEffect(() => { void look(); }, [look]);

  const release = check?.kind === "available" ? check.release : null;
  const download = async () => {
    if (!release) return;
    try {
      const file = await downloadUpdate(release);
      toast.success(file
        ? `Downloading ${file}. Run it when it is there to update.`
        : "Opened the downloads page. Pick the file for your computer.");
    } catch (e) {
      toast.error("The update was not installed", {
        description: e instanceof Error ? e.message : String(e), duration: Infinity,
      });
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="This app goes on working until you put the new version in its place."
          actions={(
            <SpaceBetween direction="horizontal" size="xs">
              <Button loading={checking} onClick={() => { setChecking(true); void look(); }}>Check now</Button>
              {release && <Button variant="primary" onClick={() => void download()}>Download update</Button>}
            </SpaceBetween>
          )}
        >
          App updates
        </Header>
      )}
    >
      <SpaceBetween size="xs">
        <Box>Current version: <strong>{check ? `v${check.currentVersion}` : "…"}</strong></Box>
        <div aria-live="polite">
          {check?.kind === "up-to-date" && <Status type="success">You have the latest version.</Status>}
          {check?.kind === "unknown" && <Status type="warning">Could not check: {check.reason}</Status>}
          {release && (
            <Status type="info">
              Version {release.version} is available
              {release.publishedAt ? `, from ${new Date(release.publishedAt).toLocaleDateString()}` : ""}
            </Status>
          )}
        </div>
        {release?.body && (
          <ExpandableSection headerText="What is new">
            <div className="log"><Prose markdown={release.body} /></div>
          </ExpandableSection>
        )}
      </SpaceBetween>
    </Container>
  );
}
