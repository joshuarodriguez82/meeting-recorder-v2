"use client";

import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type ArchiveStatus as Archive } from "@/lib/api";
import { toast } from "@/lib/notify";
import { counted } from "@/lib/table-prefs";
import { Status } from "@/components/common/status";

const MEETINGS = ["meeting", "meetings"] as const;

/** What the client list and the templates will do, which go to the
 *  archive as well, by the newest file. */
function sharedLine(files: NonNullable<Archive["shared_state"]>[string][]): string {
  if (files.some((f) => f.direction === "pull")) return "Clients and templates: newer in the archive, will be fetched";
  if (files.some((f) => f.direction === "push")) return "Clients and templates: newer here, will be copied";
  return "Clients and templates: in sync";
}

/** How far the archive is, by what is saved and not by what is typed in
 *  the field above. Nothing while there is no archive. */
export function ArchiveStatus({ savedAt }: { savedAt: number }) {
  const [archive, setArchive] = useState<Archive | null>(null);
  const [syncing, setSyncing] = useState(false);
  useEffect(() => {
    let gone = false;
    api.getArchiveStatus().then((a) => { if (!gone) setArchive(a); }, () => { if (!gone) setArchive(null); });
    return () => { gone = true; };
  }, [savedAt]);
  if (!archive?.folder) return null;

  const sync = async () => {
    setSyncing(true);
    try {
      const res = await api.syncArchive();
      setArchive(res);
      toast.success(res.queued
        ? `Queued ${counted(res.queued, ["session", "sessions"])} to copy into the archive`
        : "Everything is in the archive already");
    } catch (e) {
      toast.error(`Sync failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSyncing(false);
    }
  };

  const files = Object.values(archive.shared_state ?? {});
  const cleared = files.reduce((n, f) => n + (f.sanitized_cleared?.length ?? 0), 0);
  const warnings = [
    ...(archive.folder_present ? [] : [
      "The folder can't be reached now. Its sync app is off, the drive is not there, or it was moved. Nothing is copied until it is back.",
    ]),
    ...files.flatMap((f) => (f.reason ? [f.reason] : [])),
    ...(cleared ? [`Cleared ${counted(cleared, ["folder path that belongs", "folder paths that belong"])} to another computer`] : []),
  ];
  return (
    <SpaceBetween size="xs">
      <div className="inline-edit">
        <Button
          loading={syncing}
          disabled={!archive.folder_present}
          disabledReason="The folder can't be reached"
          onClick={() => void sync()}
        >
          Sync now
        </Button>
        <Box>
          {counted(archive.sessions_in_archive, MEETINGS)} in the archive, {archive.sessions_local} on
          this computer, {archive.pending} to copy
        </Box>
      </div>
      {files.length > 0 && <Box color="text-body-secondary">{sharedLine(files)}</Box>}
      {warnings.map((w, i) => <div key={i}><Status type="warning">{w}</Status></div>)}
    </SpaceBetween>
  );
}
