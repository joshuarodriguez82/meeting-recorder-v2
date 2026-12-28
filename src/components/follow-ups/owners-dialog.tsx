"use client";

import { useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Checkbox from "@cloudscape-design/components/checkbox";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Modal from "@cloudscape-design/components/modal";
import Multiselect from "@cloudscape-design/components/multiselect";
import SpaceBetween from "@cloudscape-design/components/space-between";
import TokenGroup from "@cloudscape-design/components/token-group";
import { api, type OwnerAlias, type OwnerSuggestionGroup } from "@/lib/api";
import { toast } from "@/lib/notify";
import { aggregateRawOwners } from "@/lib/owner-grouping";
import { useLoaded } from "@/lib/use-loaded";
import { Alerted } from "@/components/common/alerted";
import { Status } from "@/components/common/status";

/** Runs one change at a time. True when it went through. */
type Change = (what: () => Promise<unknown>, done: string) => Promise<boolean>;

/**
 * One person can be written in several ways. A group makes them one
 * owner to filter by; what the meetings say stays as it is.
 */
export function OwnersDialog({ names, groups, onChanged, onClose }: {
  /** The owners of the follow-ups, as they are written. */
  names: string[];
  groups: OwnerAlias[];
  onChanged: () => Promise<void>;
  onClose: () => void;
}) {
  const suggested = useLoaded(() => api.getOwnerSuggestions().then((r) => r.groups ?? []));
  const [busy, setBusy] = useState(false);

  const change: Change = async (what, done) => {
    setBusy(true);
    try {
      await what();
      if (done) toast.success(done);
      return true;
    } catch (e) {
      toast.error("It was not saved", { description: e instanceof Error ? e.message : String(e) });
      return false;
    } finally {
      // Also after a failure: part of it may have gone through.
      await Promise.all([onChanged(), suggested.again()]);
      setBusy(false);
    }
  };

  return (
    <Modal
      visible
      size="large"
      header="Manage owners"
      onDismiss={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <SpaceBetween size="l">
        <Box>
          Put the different ways one person is written together, and they are
          one owner to filter by. The meetings keep what they say.
        </Box>
        <section>
          <SpaceBetween size="s">
            <Header variant="h3">Suggested</Header>
            {suggested.data?.map((g) => (
              <Suggestion key={g.group_id} group={g} busy={busy} change={change} />
            ))}
            {!!suggested.error && (
              <Alerted header="The suggestions could not be loaded">
                {suggested.error instanceof Error ? suggested.error.message : String(suggested.error)}
              </Alerted>
            )}
            {!suggested.data && suggested.loading && <Status type="loading">Looking for names that are alike</Status>}
            {suggested.data?.length === 0 && (
              <Box color="text-body-secondary">
                No names look alike now. New ones come with new meetings.
              </Box>
            )}
          </SpaceBetween>
        </section>
        <section>
          <SpaceBetween size="s">
            <Header variant="h3">Groups</Header>
            {groups.map((g) => <Group key={g.id} group={g} busy={busy} change={change} />)}
            {!groups.length && <Box color="text-body-secondary">No groups yet.</Box>}
          </SpaceBetween>
        </section>
        <ByHand names={names} groups={groups} busy={busy} change={change} />
      </SpaceBetween>
    </Modal>
  );
}

function Suggestion({ group, busy, change }: {
  group: OwnerSuggestionGroup; busy: boolean; change: Change;
}) {
  const [name, setName] = useState(group.suggested_canonical);
  const [left, setLeft] = useState<ReadonlySet<string>>(new Set());
  const keys = group.members.map((m) => m.key).filter((k) => !left.has(k));
  const called = name.trim();
  return (
    <Container>
      <SpaceBetween size="s">
        <div role="group" aria-label={`Names like ${group.suggested_canonical}`}>
          <SpaceBetween direction="horizontal" size="m">
            {group.members.map((m) => (
              <Checkbox
                key={m.key}
                checked={!left.has(m.key)}
                onChange={({ detail }) => setLeft((prev) => {
                  const next = new Set(prev);
                  if (detail.checked) next.delete(m.key);
                  else next.add(m.key);
                  return next;
                })}
              >
                {m.display} ({m.count})
              </Checkbox>
            ))}
          </SpaceBetween>
        </div>
        <FormField label="Show them as" className="narrow-field">
          <Input value={name} onChange={({ detail }) => setName(detail.value)} />
        </FormField>
        <SpaceBetween direction="horizontal" size="xs">
          <Button
            disabled={busy || !keys.length || !called}
            onClick={() => void change(
              () => api.createOwnerAlias(called, keys), `Merged into "${called}"`)}
          >
            Merge
          </Button>
          <Button
            disabled={busy}
            onClick={() => void change(async () => {
              const [first, ...others] = group.members;
              await Promise.all(others.map((m) => api.rejectOwnerSuggestion(first.key, m.key)));
            }, "")}
          >
            Not the same person
          </Button>
        </SpaceBetween>
      </SpaceBetween>
    </Container>
  );
}

function Group({ group, busy, change }: { group: OwnerAlias; busy: boolean; change: Change }) {
  const [name, setName] = useState(group.canonical);
  const called = name.trim();
  return (
    <Container>
      <SpaceBetween size="s">
        <SpaceBetween direction="horizontal" size="xs" alignItems="end">
          <FormField label="Shown as">
            <Input value={name} onChange={({ detail }) => setName(detail.value)} />
          </FormField>
          <Button
            disabled={busy || !called || called === group.canonical}
            ariaLabel={`Rename ${group.canonical}`}
            onClick={() => void change(
              () => api.updateOwnerAlias(group.id, { canonical: called }), `Renamed to "${called}"`)}
          >
            Rename
          </Button>
        </SpaceBetween>
        <TokenGroup
          items={group.members.map((m) => ({
            label: m, dismissLabel: `Split off ${m}`, disabled: busy,
          }))}
          onDismiss={({ detail }) => {
            const key = group.members[detail.itemIndex];
            void change(() => api.updateOwnerAlias(group.id, { remove_members: [key] }), `"${key}" is on its own again`);
          }}
        />
        <Button
          disabled={busy}
          ariaLabel={`Split up ${group.canonical}`}
          onClick={() => void change(() => api.deleteOwnerAlias(group.id), `"${group.canonical}" is split up`)}
        >
          Split up
        </Button>
      </SpaceBetween>
    </Container>
  );
}

function ByHand({ names, groups, busy, change }: {
  names: string[]; groups: OwnerAlias[]; busy: boolean; change: Change;
}) {
  const [picked, setPicked] = useState<readonly string[]>([]);
  const [name, setName] = useState("");
  // Whoever is in a group already belongs there.
  const free = useMemo(() => {
    const taken = new Set(groups.flatMap((g) => g.members));
    const { counts, display } = aggregateRawOwners(names);
    return Object.keys(counts).filter((k) => !taken.has(k))
      .map((k) => ({ value: k, label: display[k] || k, count: counts[k] }))
      .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
      .map(({ count, ...o }) => ({ ...o, labelTag: String(count) }));
  }, [names, groups]);
  // `free` has the most used one first, which is the name to go by.
  const chosen = free.filter((o) => picked.includes(o.value));
  const called = name.trim() || chosen[0]?.label || "";
  return (
    <section>
      <SpaceBetween size="s">
        <Header variant="h3">Merge others</Header>
        <FormField label="Names" description="Pick two or more that are one person.">
          <Multiselect
            selectedOptions={chosen}
            onChange={({ detail }) => setPicked(detail.selectedOptions.map((o) => o.value ?? ""))}
            options={free}
            filteringType="auto"
            placeholder="Pick names"
            empty="Every name is in a group"
            deselectAriaLabel={(o) => `Take out ${o.label}`}
            expandToViewport
          />
        </FormField>
        <FormField label="Show them as" className="narrow-field">
          <Input
            value={name}
            placeholder={chosen[0]?.label ?? ""}
            onChange={({ detail }) => setName(detail.value)}
          />
        </FormField>
        <Button
          disabled={busy || chosen.length < 2}
          onClick={async () => {
            const keys = chosen.map((o) => o.value);
            if (await change(() => api.createOwnerAlias(called, keys), `Merged into "${called}"`)) {
              setPicked([]);
              setName("");
            }
          }}
        >
          Merge these
        </Button>
      </SpaceBetween>
    </section>
  );
}
