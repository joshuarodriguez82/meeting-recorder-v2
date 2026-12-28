"use client";

import { useState } from "react";
import Badge, { type BadgeProps } from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Modal from "@cloudscape-design/components/modal";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api, type EngagementOverlay } from "@/lib/api";
import { said } from "@/lib/engagement";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { useLoaded } from "@/lib/use-loaded";
import { Alerted } from "@/components/common/alerted";

const COLOR: Record<string, BadgeProps["color"]> = {
  active: "blue", "at-risk": "red", won: "green",
};
// What the backend takes, for when it cannot be asked.
const STATUSES = ["active", "on-hold", "at-risk", "won", "lost", "archived"];
const NONE = { value: "", label: "None" };

interface Props {
  client: string;
  project: string;
  details: EngagementOverlay;
  onSaved: (details: EngagementOverlay) => void;
}

/** What no meeting says: written down by hand. */
export function EngagementDetails(props: Props) {
  const { details } = props;
  const [editing, setEditing] = useState(false);
  const none = !details.status && !details.exec_sponsor && !details.next_milestone && !details.notes;
  return (
    <>
      <Container
        header={(
          <Header variant="h2" actions={<Button onClick={() => setEditing(true)}>{none ? "Add details" : "Edit"}</Button>}>
            Details
          </Header>
        )}
      >
        {none ? (
          <Box color="text-body-secondary">
            Write down what no meeting says: the status, the executive
            sponsor, the next milestone and your notes.
          </Box>
        ) : (
          <SpaceBetween size="m">
            <KeyValuePairs
              columns={4}
              items={[
                { label: "Status", value: details.status && <Badge color={COLOR[details.status] ?? "grey"}>{said(details.status)}</Badge> },
                { label: "Executive sponsor", value: details.exec_sponsor },
                { label: "Next milestone", value: details.next_milestone },
                { label: "Changed", value: details.updated_at && shortDate(details.updated_at) },
              ].filter((i) => i.value)}
            />
            {details.notes && (
              <KeyValuePairs items={[{ label: "Notes", value: <div className="kept-lines">{details.notes}</div> }]} />
            )}
          </SpaceBetween>
        )}
      </Container>
      {editing && <EditDetails {...props} onClose={() => setEditing(false)} />}
    </>
  );
}

function EditDetails({ client, project, details, onSaved, onClose }: Props & { onClose: () => void }) {
  const [form, setForm] = useState(details);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const known = useLoaded(() => api.engagementKnownStatuses().then((r) => r.statuses));
  const statuses = known.data?.length ? known.data : STATUSES;
  const put = (some: Partial<EngagementOverlay>) => setForm((f) => ({ ...f, ...some }));

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const { status, exec_sponsor, next_milestone, notes } = form;
      const r = await api.putEngagementOverlay(client, { project, status, exec_sponsor, next_milestone, notes });
      onSaved(r.overlay);
      toast.success("The details are saved");
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <Modal
      visible
      header={`Details of ${[client, project].filter(Boolean).join(" / ")}`}
      onDismiss={({ detail }) => {
        // A press beside the window must not lose what was typed.
        if (!busy && detail.reason !== "overlay") onClose();
      }}
      footer={(
        <SpaceBetween direction="horizontal" size="xs">
          <Button variant="primary" loading={busy} onClick={() => void save()}>Save</Button>
          <Button disabled={busy} onClick={onClose}>Cancel</Button>
        </SpaceBetween>
      )}
    >
      <SpaceBetween size="m">
        {error && <Alerted header="The details were not saved">{error}</Alerted>}
        <FormField label="Status">
          <Select
            selectedOption={form.status ? { value: form.status, label: said(form.status) } : NONE}
            onChange={({ detail }) => put({ status: detail.selectedOption.value ?? "" })}
            options={[NONE, ...statuses.map((s) => ({ value: s, label: said(s) }))]}
            expandToViewport
          />
        </FormField>
        <FormField label="Executive sponsor">
          <Input
            value={form.exec_sponsor}
            placeholder="Jane Doe, CTO"
            onChange={({ detail }) => put({ exec_sponsor: detail.value })}
          />
        </FormField>
        <FormField label="Next milestone">
          <Input
            value={form.next_milestone}
            placeholder="Signature by June 15"
            onChange={({ detail }) => put({ next_milestone: detail.value })}
          />
        </FormField>
        <FormField label="Notes">
          <Textarea
            value={form.notes}
            rows={5}
            onChange={({ detail }) => put({ notes: detail.value })}
          />
        </FormField>
      </SpaceBetween>
    </Modal>
  );
}
