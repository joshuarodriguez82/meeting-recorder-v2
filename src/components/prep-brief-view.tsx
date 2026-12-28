"use client";

import { useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api, type Meeting, type SessionSummary } from "@/lib/api";
import { clientsOf, projectsOf } from "@/lib/engagement";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { shortDate } from "@/lib/short-date";
import { suggestClient, taggedBefore } from "@/lib/suggest-client";
import { isOver, meetingKey } from "@/lib/upcoming";
import { useAnswer } from "@/lib/use-answer";
import { Alerted } from "@/components/common/alerted";
import { citedInline } from "@/components/common/cited";
import { CopyButton } from "@/components/common/copy-button";
import { DocumentsUsed, readFrom } from "@/components/common/documents-used";
import { MeetingLink } from "@/components/common/meeting-link";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";

const ANY_CLIENT = { value: "", label: "Any client" };
const ANY_PROJECT = { value: "", label: "Any project" };
// As many as the backend reads for one brief.
const READ_AT_MOST = 8;
const NO_MEETINGS = new Map<string, string>();

interface Asked { subject: string; client: string; project: string; context: string }

const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/** What to know before a meeting, from the past ones. */
export function PrepBriefView({ sessions, meetings, onOpenSession }: {
  sessions: SessionSummary[];
  meetings: Meeting[];
  onOpenSession: OpenMeeting;
}) {
  const [picked, setPicked] = useState<Meeting | null>(null);
  const [subject, setSubject] = useState("");
  const [client, setClient] = useState("");
  const [project, setProject] = useState("");
  const [context, setContext] = useState("");
  const [asked, setAsked] = useState<Asked | null>(null);
  const { answer: brief, error, loading } = useAnswer(asked, (a) =>
    api.prepBrief(a.subject, a.client, a.project, a.context));

  const upcoming = useMemo(() => meetings.filter((m) => !isOver(m)), [meetings]);
  const clients = useMemo(() => clientsOf(sessions), [sessions]);
  const projects = useMemo(() => projectsOf(sessions, client), [sessions, client]);
  const scoped = !!client || !!project;
  const reads = useMemo(() => (scoped ? sessions.filter((s) =>
    (s.has_summary || s.has_transcript) && (!client || same(s.client, client)) && (!project || s.project === project))
    .sort((a, b) => (b.started_at || "").localeCompare(a.started_at || ""))
    .slice(0, READ_AT_MOST) : []), [sessions, scoped, client, project]);

  const pick = (m: Meeting) => {
    const before = taggedBefore(m.subject, sessions);
    setPicked(m);
    setSubject(m.subject);
    // Nothing stays from the meeting that was picked before.
    setClient(before?.client || suggestClient(m.attendees ?? [], sessions) || "");
    setProject(before?.project || "");
  };
  const ready = !!subject.trim() && !loading;
  const documents = brief?.referenced_documents ?? [];

  return (
    <ContentLayout header={<Header variant="h1" description={navView("prep-brief")?.description}>Prep Brief</Header>}>
      <SpaceBetween size="l">
        <Container>
          <SpaceBetween size="l">
            {upcoming.length > 0 && (
              <FormField
                label="From your calendar"
                description="Fills in the rest, from the last meeting with that name or those people."
              >
                <Select
                  placeholder="Pick a meeting, or type one below"
                  selectedOption={picked && { value: meetingKey(picked), label: picked.subject || "No subject" }}
                  onChange={({ detail }) => {
                    const m = upcoming.find((u) => meetingKey(u) === detail.selectedOption.value);
                    if (m) pick(m);
                  }}
                  options={upcoming.map((m) => ({
                    value: meetingKey(m), label: m.subject || "No subject", description: shortDate(m.start),
                  }))}
                  filteringType={upcoming.length > 10 ? "auto" : "none"}
                />
              </FormField>
            )}
            <FormField label="Meeting">
              <Input
                value={subject}
                onChange={({ detail }) => { setSubject(detail.value); setPicked(null); }}
                placeholder="Weekly sync with Initech"
                autoComplete={false}
              />
            </FormField>
            <div className="field-grid">
              <FormField label="Client">
                <Select
                  selectedOption={client ? { value: client, label: client } : ANY_CLIENT}
                  onChange={({ detail }) => { setClient(detail.selectedOption.value ?? ""); setProject(""); }}
                  options={[ANY_CLIENT, ...clients.map((c) => ({ value: c, label: c }))]}
                  filteringType={clients.length > 10 ? "auto" : "none"}
                />
              </FormField>
              <FormField label="Project">
                <Select
                  disabled={!projects.length}
                  selectedOption={project ? { value: project, label: project } : ANY_PROJECT}
                  onChange={({ detail }) => setProject(detail.selectedOption.value ?? "")}
                  options={[ANY_PROJECT, ...projects.map((p) => ({ value: p, label: p }))]}
                />
              </FormField>
            </div>
            <FormField
              label="Anything to add?"
              description="What past meetings can't know. The brief takes it as fact."
            >
              <Textarea
                value={context}
                onChange={({ detail }) => setContext(detail.value)}
                rows={3}
                placeholder="Their CFO joined and wants a 60-day plan."
              />
            </FormField>
            {scoped ? (
              <div>
                <Box variant="awsui-key-label">The brief reads</Box>
                {reads.length ? (
                  <ul className="plain-list">
                    {reads.map((s) => (
                      <li key={s.session_id}>
                        <MeetingLink id={s.session_id} name={s.display_name} onOpen={onOpenSession} />
                        , {shortDate(s.started_at)}
                      </li>
                    ))}
                  </ul>
                ) : <Box color="text-body-secondary">No processed meetings here. It reads your latest ones instead.</Box>}
                {client && (
                  <Box color="text-body-secondary">
                    With a knowledge folder, it also reads what fits in the client&apos;s documents.
                  </Box>
                )}
              </div>
            ) : (
              <Box color="text-body-secondary">
                Without a client, the brief reads your {READ_AT_MOST} latest processed meetings and no documents.
              </Box>
            )}
            <Button
              variant="primary"
              loading={loading}
              disabled={!ready}
              onClick={() => setAsked({ subject: subject.trim(), client, project, context })}
            >
              Write brief
            </Button>
            {loading && <Status type="loading">Reading past meetings and writing the brief</Status>}
          </SpaceBetween>
        </Container>
        {error && <Alerted header="The brief was not written">{error}</Alerted>}
        {brief && asked && (
          <Container
            header={(
              <Header
                variant="h2"
                description={`From ${readFrom(brief.related_count, documents.length)}`}
                actions={<CopyButton text={brief.brief} />}
              >
                {asked.subject}
              </Header>
            )}
          >
            <SpaceBetween size="m">
              <Prose markdown={brief.brief} inline={citedInline(NO_MEETINGS)} />
              <DocumentsUsed documents={documents} />
            </SpaceBetween>
          </Container>
        )}
      </SpaceBetween>
    </ContentLayout>
  );
}
