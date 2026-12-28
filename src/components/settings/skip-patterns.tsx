"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import SpaceBetween from "@cloudscape-design/components/space-between";
import TokenGroup from "@cloudscape-design/components/token-group";
import { api } from "@/lib/api";
import { toast } from "@/lib/notify";
import { counted } from "@/lib/table-prefs";
import { useLoaded } from "@/lib/use-loaded";

/** Words in a title that keep a meeting from being recorded by itself. */
export function SkipPatterns() {
  const { data, set } = useLoaded(api.getAutoRecordBlocklist);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const patterns = data?.patterns ?? [];
  const meetings = data?.subjects?.length ?? 0;

  const change = async (ask: () => ReturnType<typeof api.addAutoRecordBlocklistPattern>, failed: string) => {
    setBusy(true);
    try {
      set(await ask());
      return true;
    } catch (e) {
      toast.error(`${failed}: ${e instanceof Error ? e.message : e}`);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    const word = text.trim();
    if (word && !busy
      && await change(() => api.addAutoRecordBlocklistPattern(word), `"${word}" was not added`)) {
      setText("");
      toast.success(`Meetings with "${word}" in the title are not recorded by themselves`);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="A meeting with one of these in its title is never recorded automatically. Capitals make no difference."
        >
          Auto-record skip patterns
        </Header>
      )}
    >
      <SpaceBetween size="s">
        <FormField
          label="Words to skip"
          secondaryControl={<Button loading={busy} disabled={!text.trim()} onClick={() => void add()}>Add</Button>}
        >
          <Input
            value={text}
            onChange={({ detail }) => setText(detail.value)}
            onKeyDown={({ detail }) => { if (detail.key === "Enter") void add(); }}
            placeholder="e.g. canceled"
            autoComplete={false}
          />
        </FormField>
        {patterns.length ? (
          <TokenGroup
            items={patterns.map((p) => ({ label: p, dismissLabel: `Remove ${p}`, disabled: busy }))}
            onDismiss={({ detail }) => {
              const p = patterns[detail.itemIndex];
              void change(() => api.removeAutoRecordBlocklistPattern(p), `"${p}" was not removed`);
            }}
          />
        ) : (
          <Box color="text-body-secondary">
            No patterns yet. &quot;canceled&quot; skips the meetings Outlook renames when they are
            called off.
          </Box>
        )}
        {meetings > 0 && (
          <Box color="text-body-secondary">
            {counted(meetings, ["single meeting is", "single meetings are"])} skipped as well. Change
            that in Record, under the menu of the meeting.
          </Box>
        )}
      </SpaceBetween>
    </Container>
  );
}
