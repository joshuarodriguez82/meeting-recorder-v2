import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, openExternal, type ComposeLink, type SessionFull } from "@/lib/api";
import { followUpNotice } from "@/lib/follow-up-result";
import { finalizeNote, isFinalizing, meetingProblems, type StateNote } from "@/lib/meeting-state";
import type { MeetingTab } from "@/lib/meeting-tabs";
import { toast } from "@/lib/notify";

import { callClock } from "@/lib/recap";
import { useRecordingStatus } from "@/lib/recording-status";
import { useMediaUrl } from "@/lib/use-media-url";
import { CopyButton } from "@/components/common/copy-button";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";
import { Suggest } from "@/components/common/suggest";
import type { useMeeting } from "./use-meeting";
import type { MeetingFormState } from "./use-meeting-form";

type Meeting = ReturnType<typeof useMeeting>;

/** Emails that are web addresses only: in no mailbox until opened. */
export interface PreparedEmails {
  links: ComposeLink[];
  message: string;
}

/** How the client got filled in, or why it was left empty. */
function clientHint(s: SessionFull): string {
  const detail = s.client_source_detail || "";
  switch (s.client_source) {
    case null: case undefined: case "": return "";
    case "subject_match": return `Filled in from the meeting title. ${detail}`.trim();
    case "domain_history": return `Filled in from the attendees' email domains. ${detail}`.trim();
    case "ambiguous": return `Left empty on purpose. ${detail}`.trim();
    case "none": return "No client could be told from this meeting.";
    default: return detail;
  }
}

function Note({ note }: { note: StateNote }) {
  return note.type === "in-progress"
    ? <Status type="in-progress">{note.text}</Status>
    : <Alert type={note.type}>{note.text}</Alert>;
}

function CatchUp({ m, meeting }: { m: Meeting; meeting: SessionFull }) {
  const brief = meeting.catch_up;
  if (!brief && (!meeting.segments.length || meeting.processing_now)) return null;
  const make = (
    <Button
      loading={m.running === "catch_up"}
      disabled={!!m.running}
      onClick={() => void m.run("catch_up", () => api.makeCatchUp(meeting.session_id),
        "", "The brief could not be written")}
    >
      {brief ? "Write it again" : "Catch me up"}
    </Button>
  );
  if (!brief) {
    return (
      <Container>
        <SpaceBetween size="s">
          <Box>
            Weren&apos;t in this meeting? Get a short brief: what was decided,
            what is asked of you, what is still open, and what changed since
            the last meeting with this client.
          </Box>
          {make}
        </SpaceBetween>
      </Container>
    );
  }
  const before = brief.compared_with;
  const parts: [string, string[]][] = [
    ["Decided", brief.decisions],
    ["Asked of you or your team", brief.asks_of_you],
    ["Still open", brief.open_questions],
    [before
      ? `Changed since ${before.display_name || "last time"} (${(before.started_at || "").slice(0, 10)})`
      : "", brief.changes_since_last],
    ["Worth hearing yourself", brief.worth_hearing.map((w) => `${w.at}: ${w.why}`)],
  ];
  return (
    <Container
      header={(
        <Header
          variant="h3"
          actions={make}
          description="Written by AI from the transcript. Also exported with the meeting's other files."
        >
          What I missed
        </Header>
      )}
    >
      <SpaceBetween size="s">
        {brief.headline && <Box fontWeight="bold">{brief.headline}</Box>}
        {parts.filter(([label, items]) => label && items.length).map(([label, items]) => (
          <div key={label}>
            <Box variant="awsui-key-label">{label}</Box>
            <ul className="plain-list">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </div>
        ))}
      </SpaceBetween>
    </Container>
  );
}

function CallRecap({ recap }: { recap: SessionFull["live_recap"] }) {
  if (!recap || !("recap" in recap) || !recap.recap) return null;
  return (
    <Container
      header={(
        <Header
          variant="h3"
          description={`As of ${callClock(recap.as_of_s)}`}
          actions={<CopyButton text={recap.recap} />}
        >
          Recap during the call
        </Header>
      )}
    >
      <Prose markdown={recap.recap} />
    </Container>
  );
}

function Emails({ emails, onDismiss }: { emails: PreparedEmails; onDismiss: () => void }) {
  return (
    <Container
      header={(
        <Header
          variant="h3"
          description={emails.message}
          actions={<Button onClick={onDismiss}>Dismiss</Button>}
        >
          Follow-up emails to open
        </Header>
      )}
    >
      <SpaceBetween size="s">
        {emails.links.map((link, i) => (
          <div key={`${link.owner}${i}`}>
            <Box fontWeight="bold">{link.display_name || link.owner}</Box>
            <Box variant="small" display="block">
              {link.address || "No address: it opens with an empty To field"}
              {link.truncated && " · shortened in the link, so copy the full text"}
            </Box>
            <SpaceBetween direction="horizontal" size="xs">
              <Button iconName="external" onClick={() => void openExternal(link.url)}>Open</Button>
              <CopyButton text={link.body} label="Copy full text" />
            </SpaceBetween>
          </div>
        ))}
      </SpaceBetween>
    </Container>
  );
}

function useTemplates(): string[] {
  const [names, setNames] = useState<string[]>(["General"]);
  useEffect(() => {
    let live = true;
    api.getTemplates()
      .then((all) => { if (live) setNames(all.map((t) => t.name)); })
      .catch(() => {});
    return () => { live = false; };
  }, []);
  return names;
}

export function OverviewTab({
  m, meeting, form, clients, projectsByClient, emails, onEmails, onTab,
}: {
  m: Meeting;
  meeting: SessionFull;
  form: MeetingFormState;
  clients: string[];
  projectsByClient: Record<string, string[]>;
  emails: PreparedEmails | null;
  onEmails: (emails: PreparedEmails | null) => void;
  onTab: (tab: MeetingTab) => void;
}) {
  const id = meeting.session_id;
  const templates = useTemplates();
  const mediaUrl = useMediaUrl();
  const { status: recorder, reachable } = useRecordingStatus();
  // The meeting's own fields cannot tell "still recording" from "its
  // audio is gone": only the recorder knows. Not claimed when it cannot
  // be asked.
  const recording = reachable && !!recorder?.is_recording && recorder.session_id === id;
  const saving = isFinalizing(meeting);
  const hasTranscript = meeting.segments.length > 0;
  const { values } = form;

  // eslint-disable-next-line react-hooks/purity -- the time so far, redrawn by each poll
  const finalize = finalizeNote(meeting, Date.now());
  const notes: StateNote[] = [
    ...(recording ? [{
      type: "in-progress" as const,
      text: "This meeting is still being recorded. Stop it to get the audio, transcript and summary. Nothing is missing.",
    }] : []),
    ...(finalize ? [finalize] : []),
    ...meetingProblems(meeting),
  ];

  const blocked = recording
    ? "Stop the recording first."
    : saving ? "The audio is still being saved." : null;
  const action = (
    kind: string, label: string, work: () => Promise<unknown>,
    done: string, tab: MeetingTab, first = false,
  ) => {
    const background = first && !!meeting.processing_now;
    const why = blocked
      ?? (background ? "Processing already. This updates when it is done." : null)
      ?? (!first && !hasTranscript ? "Process the meeting first." : null);
    return (
      <Button
        variant={first && !hasTranscript ? "primary" : "normal"}
        loading={m.running === kind || background}
        loadingText={background ? "Processing" : undefined}
        disabled={!!why || !!m.running}
        disabledReason={why ?? undefined}
        onClick={async () => {
          if (await m.run(kind, work, done, `${label} failed`)) onTab(tab);
        }}
      >
        {background ? "Processing" : label}
      </Button>
    );
  };

  const draftEmails = () => m.run("follow_ups", async () => {
    // From the action items, so those come first when there are none.
    if (!meeting.action_items) await api.actionItems(id);
    const r = await api.followUpDrafts(id);
    const links = r.compose_links ?? [];
    if (r.artifact === "compose_link" && links.length) {
      if (!m.isOpen()) {
        toast.info("Follow-up emails were not kept", {
          description: "The meeting was closed while they were prepared. Open it again to prepare them.",
        });
        return;
      }
      onEmails({ links, message: r.message || "" });
    }
    const n = followUpNotice(r);
    toast[n.kind](n.title, { description: n.description });
  }, "", "The follow-up emails failed");

  const aec = meeting.aec_outcome;
  const took = meeting.finalize_duration_s;
  return (
    <SpaceBetween size="l">
      {notes.length > 0 && (
        <SpaceBetween size="s">{notes.map((n) => <Note key={n.text} note={n} />)}</SpaceBetween>
      )}

      {meeting.audio_path && mediaUrl && !recording && !finalize && (
        <SpaceBetween size="xxs">
          <audio
            controls
            preload="metadata"
            className="player"
            aria-label="Recording"
            src={mediaUrl(`/sessions/${id}/audio`)}
          />
          {(took != null || aec?.requested) && (
            <Box variant="small">
              {[
                took != null && `Saved in ${took < 60 ? `${took.toFixed(1)}s` : `${(took / 60).toFixed(1)}m`}`,
                aec?.requested && `Echo cancellation ${aec.accepted === true ? "applied"
                  : aec.accepted === false
                    ? `not applied${aec.reason ? ` (${aec.reason})` : ""}` : "gave no result"}`,
                aec?.requested && aec.erle_db != null && `echo cut by ${aec.erle_db.toFixed(1)} dB`,
              ].filter(Boolean).join(" · ")}
            </Box>
          )}
        </SpaceBetween>
      )}

      <Container header={<Header variant="h3">AI actions</Header>}>
        <SpaceBetween size="s">
          <SpaceBetween direction="horizontal" size="xs">
            {action("process", hasTranscript ? "Process again" : "Process",
              () => api.processSession(id), "Transcript and speakers are ready", "transcript", true)}
            {action("summarize", "Summarize",
              () => api.summarize(id, values.template), "Summary is ready", "summary")}
            {action("action_items", "Action items",
              () => api.actionItems(id), "Action items are ready", "actions")}
            {action("decisions", "Decisions",
              () => api.decisions(id), "Decisions are ready", "decisions")}
            {action("requirements", "Requirements",
              () => api.requirements(id), "Requirements are ready", "requirements")}
            <Button
              iconName="envelope"
              loading={m.running === "follow_ups"}
              disabled={!!blocked || !hasTranscript || !!m.running}
              disabledReason={blocked ?? (hasTranscript ? undefined : "Process the meeting first.")}
              onClick={() => void draftEmails()}
            >
              Draft follow-up emails
            </Button>
          </SpaceBetween>
          {m.running && (
            <Status type="in-progress">
              {(reachable && recorder?.current_status) || "Working"}
            </Status>
          )}
        </SpaceBetween>
      </Container>
      {emails && <Emails emails={emails} onDismiss={() => onEmails(null)} />}

      <CatchUp m={m} meeting={meeting} />
      <CallRecap recap={meeting.live_recap} />

      <Container header={<Header variant="h3">Details</Header>}>
        <SpaceBetween size="m">
          <FormField label="Meeting name">
            <Input
              value={values.display_name}
              onChange={({ detail }) => form.set({ display_name: detail.value })}
              autoComplete={false}
            />
          </FormField>
          <Suggest
            label="Client"
            value={values.client}
            onChange={(client) => form.set({ client })}
            options={clients}
            description={(!form.edited("client") && clientHint(meeting)) || undefined}
          />
          <Suggest
            label="Project"
            value={values.project}
            onChange={(project) => form.set({ project })}
            options={projectsByClient[values.client.trim().toLowerCase()] ?? []}
          />
          <FormField label="Template" description="How the summary is written.">
            <Select
              selectedOption={{ value: values.template, label: values.template }}
              options={[...new Set([values.template, ...templates])].map((t) => ({ value: t, label: t }))}
              onChange={({ detail }) => form.set({ template: detail.selectedOption.value ?? "General" })}
            />
          </FormField>
          <Button
            variant="primary"
            loading={form.saving}
            disabled={!form.unsaved}
            onClick={() => void form.save()}
          >
            Save
          </Button>
        </SpaceBetween>
      </Container>
    </SpaceBetween>
  );
}
