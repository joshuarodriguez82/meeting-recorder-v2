"use client";

import { useCallback, useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type LiveRecap } from "@/lib/api";
import { clock } from "@/lib/elapsed";
import { toast } from "@/lib/notify";
import { CopyButton } from "@/components/common/copy-button";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";

/**
 * What has happened on the call so far, to read out and agree on before
 * it ends. The newest takes the place of the last, and is kept with the
 * meeting. The summary afterwards is still made from the whole recording.
 */
export function useRecap(recording: boolean) {
  const [recap, setRecap] = useState<LiveRecap | null>(null);
  const [busy, setBusy] = useState(false);
  const [hidden, setHidden] = useState(false);

  // The last one is still there after a look at another screen.
  useEffect(() => {
    if (!recording) return;
    let live = true;
    api.latestRecordingRecap()
      .then((r) => { if (live && r.recap) setRecap(r as LiveRecap); })
      .catch(() => {});
    return () => { live = false; setRecap(null); };
  }, [recording]);

  const make = useCallback(async () => {
    setBusy(true);
    setHidden(false);
    try {
      setRecap(await api.recordingRecap());
    } catch (e) {
      toast.error("Recap failed", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }, []);

  return { recap, busy, make, hidden, hide: () => setHidden(true) };
}

export function RecapPanel({ recap, busy, make, hidden, hide }: ReturnType<typeof useRecap>) {
  if (hidden || (!recap && !busy)) return null;
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description={recap ? `From ${recap.lines.toLocaleString()} lines` : undefined}
          actions={(
            <SpaceBetween direction="horizontal" size="xs">
              {recap && <CopyButton text={recap.recap} />}
              <Button iconName="refresh" loading={busy} onClick={() => void make()}>Recap again</Button>
              <Button variant="icon" iconName="close" ariaLabel="Hide the recap" onClick={hide} />
            </SpaceBetween>
          )}
        >
          {recap ? `Recap as of ${clock(recap.as_of_s)}` : "Recap"}
        </Header>
      )}
    >
      {recap ? <Prose markdown={recap.recap} /> : (
        <SpaceBetween size="xxs">
          <Status type="loading">Reading every line so far</Status>
          <Box variant="small">This can take up to a minute on a long call.</Box>
        </SpaceBetween>
      )}
    </Container>
  );
}
