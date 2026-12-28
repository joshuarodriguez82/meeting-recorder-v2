"use client";

import { useState } from "react";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type ClientKnowledgeStatus, type DocumentSkip } from "@/lib/api";
import { skipGroups } from "@/lib/client-roster";
import { toast } from "@/lib/notify";
import { counted } from "@/lib/table-prefs";
import { useLoaded } from "@/lib/use-loaded";
import { FolderField } from "@/components/common/folder-field";
import { Status } from "@/components/common/status";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const DOCUMENTS = ["document", "documents"] as const;
const FILES = ["file", "files"] as const;

function IndexStatus({ status: s }: { status: ClientKnowledgeStatus }) {
  const there = s.files_indexable ?? 0;
  const newer = s.unindexed_documents ?? 0;
  const other = s.files_unsupported ?? 0;
  if (!s.folder_present) {
    return (
      <Status type="warning">
        The folder is not reachable right now. Nothing is indexed until it is back.
      </Status>
    );
  }
  if (!s.indexed_documents && there) {
    // With the number: "not indexed" alone reads as an empty folder.
    return (
      <Status type="warning">
        {counted(there, DOCUMENTS)} in this folder, none indexed. Search and your AI
        assistant can&apos;t see them until you choose Reindex.
      </Status>
    );
  }
  if (!s.indexed_documents) {
    return (
      <Status type="pending">
        No readable documents in this folder
        {other > 0 && `. ${counted(other, FILES)} of other kinds left out`}
      </Status>
    );
  }
  return (
    <SpaceBetween size="xxs">
      <Status type="success">
        {counted(s.indexed_documents, DOCUMENTS)} indexed, in {counted(s.total_chunks, ["part", "parts"])}
      </Status>
      {newer > 0 && <Status type="warning">{counted(newer, DOCUMENTS)} newer, not indexed yet</Status>}
    </SpaceBetween>
  );
}

function LeftOut({ skipped }: { skipped: DocumentSkip[] }) {
  // A picture was never going to be text, so that alone is no warning.
  const problem = skipped.some((s) => !s.expected);
  return (
    <div>
      <Status type={problem ? "warning" : "info"}>{counted(skipped.length, FILES)} left out</Status>
      <ul className="plain-list">
        {skipGroups(skipped).map((g) => (
          <li key={g.reason}>{counted(g.files.length, FILES)}: {g.reason}</li>
        ))}
      </ul>
      <ExpandableSection headerText={`See all ${counted(skipped.length, FILES)}`}>
        <ul className="plain-list paths">
          {skipped.map((s, i) => <li key={i}><code>{s.file}</code>: {s.reason}</li>)}
        </ul>
      </ExpandableSection>
    </div>
  );
}

/** A folder of documents that search and questions can use. */
export function KnowledgeFolder({ client, folder, exportFolder, onSaved }: {
  client: string;
  folder: string;
  exportFolder: string;
  onSaved: (folder: string) => void;
}) {
  // null is untouched: what is set up can be read after this is shown.
  const [typed, setTyped] = useState<string | null>(null);
  const value = typed ?? folder;
  const [saving, setSaving] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const [skipped, setSkipped] = useState<DocumentSkip[]>([]);
  const status = useLoaded(() => api.getClientKnowledge(client));

  const reindex = async () => {
    setIndexing(true);
    try {
      const r = await api.reindexClientKnowledge(client);
      setSkipped(r.skipped);
      toast.success(`Indexed ${counted(r.indexed, DOCUMENTS)}`, {
        description: [
          r.unchanged > 0 && `${r.unchanged} had not changed.`,
          r.skipped.length > 0 && `${counted(r.skipped.length, FILES)} left out.`,
        ].filter(Boolean).join(" ") || undefined,
      });
    } catch (e) {
      toast.error(`The documents were not indexed: ${message(e)}`);
    } finally {
      setIndexing(false);
      void status.again();
    }
  };
  const save = async () => {
    setSaving(true);
    try {
      const { knowledge_folder } = await api.setClientConfig(client, { knowledge_folder: value.trim() });
      onSaved(knowledge_folder);
      setTyped(null);
      setSkipped([]);
      toast.success(knowledge_folder ? "Knowledge folder saved" : "Knowledge folder taken away");
      // Nothing in it can be found before it is indexed.
      if (knowledge_folder) void reindex();
      else void status.again();
    } catch (e) {
      toast.error(`The folder was not saved: ${message(e)}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description={`Statements of work, notes and other documents about ${client}. Search and answers use them.`}
          actions={folder && (
            <Button
              iconName="refresh"
              loading={indexing}
              disabled={status.data?.folder_present === false}
              onClick={() => void reindex()}
            >
              Reindex
            </Button>
          )}
        >
          Knowledge folder
        </Header>
      )}
    >
      <SpaceBetween size="m">
        <FolderField
          label="Read from"
          constraint="It is read on this computer. New documents are found by themselves if that is on in Settings."
          placeholder="Browse, or paste a path"
          value={value}
          onChange={setTyped}
        />
        {exportFolder && (
          <Checkbox
            checked={value.trim() === exportFolder.trim()}
            onChange={({ detail }) => setTyped(detail.checked ? exportFolder : "")}
            description={<span className="path">{exportFolder}</span>}
          >
            Same as the designated folder
          </Checkbox>
        )}
        <Button
          loading={saving}
          disabled={value.trim() === folder.trim()}
          ariaLabel="Save the knowledge folder"
          onClick={() => void save()}
        >
          Save
        </Button>
        {folder && status.data && !indexing && <IndexStatus status={status.data} />}
        {folder && indexing && <Status type="in-progress">Indexing the documents</Status>}
        {folder && !status.data && !!status.error && (
          <Status type="warning">What is indexed could not be read: {message(status.error)}</Status>
        )}
        {skipped.length > 0 && <LeftOut skipped={skipped} />}
      </SpaceBetween>
    </Container>
  );
}
