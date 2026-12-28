"use client";

import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, formatBytes } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { toast } from "@/lib/notify";
import { counted } from "@/lib/table-prefs";
import { useLoaded } from "@/lib/use-loaded";
import { NumberField, SwitchField, type SettingsProps } from "./fields";

const why = (e: unknown) => (e instanceof Error ? e.message : String(e));

const EMPTY = ["empty meeting", "empty meetings"] as const;

/** Old audio, and meetings that have nothing in them. */
export function Storage({ settings, update }: SettingsProps) {
  const stats = useLoaded(api.getRetentionStats);
  const [cleaning, setCleaning] = useState(false);
  const { retention_processed_days: processed, retention_unprocessed_days: unprocessed } = settings;

  const clean = async () => {
    const what = [
      processed > 0 && `processed audio older than ${counted(processed, ["day", "days"])}`,
      unprocessed > 0 && `audio that was never processed, older than ${counted(unprocessed, ["day", "days"])}`,
    ].filter(Boolean).join(", and ");
    if (!(await confirmDialog(
      `This deletes ${what}. Copies the app made of it in client folders go too. Transcripts, summaries and the rest stay. The audio can't be brought back.`,
      { title: "Clean up old audio now?" },
    ))) return;
    setCleaning(true);
    try {
      const res = await api.runRetentionCleanup(processed, unprocessed);
      toast.success(`Freed ${formatBytes(res.bytes_freed)} from ${counted(res.deleted_count, ["file", "files"])}`);
      await stats.again();
    } catch (e) {
      toast.error(`Cleanup failed: ${why(e)}`);
    } finally {
      setCleaning(false);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description={stats.data
            ? `${formatBytes(stats.data.total_bytes)} in use: ${counted(stats.data.session_count, ["meeting", "meetings"])}, ${counted(stats.data.wav_count, ["audio file", "audio files"])}`
            : undefined}
          actions={(
            <Button
              loading={cleaning}
              disabled={processed <= 0 && unprocessed <= 0}
              disabledReason="Both are 0, so nothing would be deleted"
              onClick={() => void clean()}
            >
              Clean up now
            </Button>
          )}
        >
          Storage
        </Header>
      )}
    >
      <SpaceBetween size="l">
        <SwitchField
          label="Delete old audio automatically"
          description="Only the audio goes. Transcripts, summaries, action items and decisions stay."
          checked={settings.retention_enabled}
          onChange={(retention_enabled) => update({ retention_enabled })}
        />
        <ColumnLayout columns={2}>
          <NumberField
            label="Processed audio (days)"
            constraint="Deleted after this many days. 0 keeps it."
            min={0}
            max={365}
            value={processed}
            onChange={(v) => update({ retention_processed_days: v })}
          />
          <NumberField
            label="Unprocessed audio (days)"
            constraint="Has no transcript yet, so there is nothing else left of it. 0 keeps it."
            min={0}
            max={365}
            value={unprocessed}
            onChange={(v) => update({ retention_unprocessed_days: v })}
          />
        </ColumnLayout>
        <EmptyMeetings />
      </SpaceBetween>
    </Container>
  );
}

/** Left behind when a recording broke off: no audio, no text. */
function EmptyMeetings() {
  const { data, again } = useLoaded(api.listGhostSessions);
  const [busy, setBusy] = useState(false);
  const count = data?.count ?? 0;
  if (!count) return null;
  const remove = async () => {
    if (!(await confirmDialog(
      "They have no audio, transcript, summary or notes. " +
      "If another computer records into the same folder, let it finish syncing first.",
      { title: `Delete ${counted(count, EMPTY)}?` },
    ))) return;
    setBusy(true);
    try {
      const res = await api.deleteGhostSessions({ min_age_days: 0 });
      if (!Array.isArray(res.deleted) || !Array.isArray(res.errors)) {
        // Not "0 deleted", which would hide that something is wrong.
        toast.warning("The answer was not complete. Look in Sessions for what was deleted.");
      } else if (res.errors.length) {
        toast.warning(`Deleted ${counted(res.deleted.length, EMPTY)}. ${res.errors.length} stayed; the backend log says why.`);
      } else {
        toast.success(`Deleted ${counted(res.deleted.length, EMPTY)}`);
      }
      await again();
    } catch (e) {
      toast.error(`They were not deleted: ${why(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Alert
      type="warning"
      header={counted(count, EMPTY)}
      action={<Button loading={busy} onClick={() => void remove()}>Delete {counted(count, EMPTY)}</Button>}
    >
      They are in Sessions but have no audio, transcript, summary or notes, usually after a crash while
      recording. Those older than 14 days are deleted when the app starts. A finished meeting whose
      audio was cleaned up is not one of them.
    </Alert>
  );
}
