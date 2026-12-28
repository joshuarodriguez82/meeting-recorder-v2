"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import { toast } from "@/lib/notify";
import { inDataFolder } from "@/lib/platform";
import { counted } from "@/lib/table-prefs";
import { Status } from "@/components/common/status";
import { useLoaded } from "@/lib/use-loaded";

const MEETINGS = ["meeting", "meetings"] as const;
const BATCH = 25;
// 1,000 meetings. A wrong count from the backend can't keep it going.
const MOST_BATCHES = 40;

/** Search by meaning. New meetings are added as they are processed; this
 *  is for the older ones. */
export function SearchIndex() {
  const { data, error, loading, again } = useLoaded(api.searchIndexStatus);
  const [running, setRunning] = useState(false);
  const missing = data ? Math.max(0, data.total_sessions - data.indexed_sessions) : 0;

  const index = async () => {
    setRunning(true);
    let added = 0;
    try {
      for (let i = 0; i < MOST_BATCHES; i += 1) {
        const res = await api.searchIndexBackfill(BATCH);
        added += res.embedded_count;
        await again();
        if (res.remaining === 0) {
          toast.success(`Added ${counted(added, MEETINGS)} to search`);
          return;
        }
        if (res.embedded_count === 0) {
          toast.warning(`${counted(res.remaining, MEETINGS)} could not be added. The backend log says why.`);
          return;
        }
      }
      toast.warning("There are more to add. Click it again to go on.");
    } catch (e) {
      toast.error(`Search was not updated: ${e instanceof Error ? e.message : e}`);
    } finally {
      setRunning(false);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Lets you find a meeting by what was meant, not only by the words. It is made on this computer. New meetings are added by themselves."
          actions={(
            <Button
              iconName="refresh" loading={loading && !running} disabled={running}
              onClick={() => void again()}
            >
              Refresh
            </Button>
          )}
        >
          Search index
        </Header>
      )}
    >
      {!data ? (
        error
          ? <Status type="error">It could not be checked: {error instanceof Error ? error.message : String(error)}</Status>
          : <Status type="loading">Checking</Status>
      ) : (
        <SpaceBetween size="xs">
          {!data.available && (
            <Status type="warning">
              The package sentence-transformers is missing. To put it back, quit the app,
              delete {inDataFolder(".venv")} and start the app again.
            </Status>
          )}
          {data.available && missing === 0 && data.total_sessions > 0 && (
            <Status type="success">All meetings indexed</Status>
          )}
          <Box>
            {data.indexed_sessions} of {counted(data.total_sessions, MEETINGS)}, with the model{" "}
            <Box variant="code" display="inline">{data.model_id}</Box>
          </Box>
          {data.available && missing > 0 && (
            <div className="inline-edit">
              <Button loading={running} onClick={() => void index()}>
                Index {counted(missing, MEETINGS)} now
              </Button>
              <Box variant="small">
                {running ? "You can go on working." : "They are also added when the app starts."}
              </Box>
            </div>
          )}
        </SpaceBetween>
      )}
    </Container>
  );
}
