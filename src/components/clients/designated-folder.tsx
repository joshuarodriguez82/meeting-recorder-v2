"use client";

import { useEffect, useRef, useState } from "react";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type ClientExportStatus } from "@/lib/api";
import { pluralMeetings } from "@/lib/client-admin";
import { toast } from "@/lib/notify";
import { useLoaded } from "@/lib/use-loaded";
import { FolderField } from "@/components/common/folder-field";
import { Status } from "@/components/common/status";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** How long a queued copy takes to show in the count. */
const COPIED_MS = 4000;

function CopyStatus({ status: s }: { status: ClientExportStatus }) {
  if (!s.folder_present) {
    return (
      <Status type="warning">
        The folder is not reachable right now. Nothing is copied until it is back.
      </Status>
    );
  }
  if (!s.exportable) return <Status type="pending">No processed meetings to copy yet</Status>;
  if (s.mirrored >= s.exportable) {
    return <Status type="success">{pluralMeetings(s.exportable)} copied</Status>;
  }
  return (
    <Status type="warning">
      {s.mirrored} of {pluralMeetings(s.exportable)} copied, {s.exportable - s.mirrored} missing
    </Status>
  );
}

/** Where a client's recordings and notes are copied to. */
export function DesignatedFolder({ client, folder, onSaved }: {
  client: string;
  folder: string;
  onSaved: (folder: string) => void;
}) {
  // null is untouched: what is set up can be read after this is shown.
  const [typed, setTyped] = useState<string | null>(null);
  const value = typed ?? folder;
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const status = useLoaded(() => api.getClientExportStatus(client));
  const later = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(later.current), []);

  const save = async () => {
    setSaving(true);
    try {
      const { export_folder } = await api.setClientConfig(client, { export_folder: value.trim() });
      onSaved(export_folder);
      setTyped(null);
      toast.success(export_folder ? "Designated folder saved" : "Designated folder taken away");
      void status.again();
    } catch (e) {
      toast.error(`The folder was not saved: ${message(e)}`);
    } finally {
      setSaving(false);
    }
  };
  const sync = async () => {
    setSyncing(true);
    try {
      const { queued } = await api.reconcileClientExports(client);
      toast.success(queued
        ? `Copying ${pluralMeetings(queued)} to the folder` : "Everything is in the folder already");
      later.current = setTimeout(() => void status.again(), COPIED_MS);
    } catch (e) {
      toast.error(`Nothing was copied: ${message(e)}`);
    } finally {
      setSyncing(false);
    }
  };
  const openFolder = () => api.openFolder({ kind: "client", client })
    .catch((e) => toast.error(`The folder did not open: ${message(e)}`));

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description={`Recordings, transcripts and notes of ${client} are copied here once they are processed.`}
          actions={folder && (
            <SpaceBetween direction="horizontal" size="xs">
              <Button onClick={() => void openFolder()}>Open folder</Button>
              <Button
                loading={syncing}
                disabled={!status.data?.folder_present}
                onClick={() => void sync()}
              >
                Sync now
              </Button>
            </SpaceBetween>
          )}
        >
          Designated folder
        </Header>
      )}
    >
      <SpaceBetween size="m">
        <FolderField
          label="Copy to"
          constraint="Leave it empty to copy nothing."
          placeholder="Browse, or paste a path"
          value={value}
          onChange={setTyped}
        />
        <Button
          loading={saving}
          disabled={value.trim() === folder.trim()}
          ariaLabel="Save the designated folder"
          onClick={() => void save()}
        >
          Save
        </Button>
        {folder && status.data && <CopyStatus status={status.data} />}
        {folder && !status.data && !!status.error && (
          <Status type="warning">What was copied could not be read: {message(status.error)}</Status>
        )}
      </SpaceBetween>
    </Container>
  );
}
