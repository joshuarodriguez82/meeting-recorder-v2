"use client";

import { useEffect, useMemo, useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button, { type ButtonProps } from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Toggle from "@cloudscape-design/components/toggle";
import { api, type SemanticSearchResult, type SessionSummary } from "@/lib/api";
import { clock } from "@/lib/elapsed";
import { clientsOf, projectsOf } from "@/lib/engagement";
import { findWords, isQuestion, type WordHit } from "@/lib/knowledge-search";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { counted } from "@/lib/table-prefs";
import { useAnswer } from "@/lib/use-answer";
import { useKeptFocus } from "@/lib/use-kept-focus";
import { useLoaded } from "@/lib/use-loaded";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { MeetingLink } from "@/components/common/meeting-link";
import { Status } from "@/components/common/status";
import { AnswerList } from "@/components/knowledge/answer-list";
import { useAnswers } from "@/components/knowledge/use-answers";
import { useTranscripts } from "@/components/knowledge/use-transcripts";

type Mode = "words" | "meaning";

const ALL_CLIENTS = { value: "", label: "All clients" };
const ALL_PROJECTS = { value: "", label: "All projects" };
const FOUND_AT_MOST = 15;
// A pause in typing, as each search by meaning is some work.
const PAUSE_MS = 400;
const NONE: SessionSummary[] = [];

const day = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString() : "-");
const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

interface Scope { query: string; client: string; project: string }

/**
 * One place to look through every meeting and document. Looking costs
 * nothing and runs while the query is typed. An answer is a paid AI call
 * and only comes when it is asked for.
 */
export function KnowledgeView({ sessions, onOpenSession }: {
  sessions: SessionSummary[];
  onOpenSession: OpenMeeting;
}) {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<Mode>("words");
  const [spoken, setSpoken] = useState(false);
  const [client, setClient] = useState("");
  const [project, setProject] = useState("");
  const { answers, streaming, ask, stop, clear } = useAnswers();
  const press = useKeptFocus<ButtonProps.Ref>(streaming);
  const query = text.trim();
  const clients = useMemo(() => clientsOf(sessions), [sessions]);
  const projects = useMemo(() => (client ? projectsOf(sessions, client) : []), [sessions, client]);

  const answerIt = () => ask(query, client, project);
  const offer = !streaming && isQuestion(query) && answers[0]?.question !== query;

  return (
    <ContentLayout header={<Header variant="h1" description={navView("knowledge-base")?.description}>Knowledge Base</Header>}>
      <SpaceBetween size="l">
        <Container>
          <SpaceBetween size="m">
            <div className="ask-row">
              <Input
                type="search"
                value={text}
                onChange={({ detail }) => setText(detail.value)}
                onKeyDown={(e) => {
                  if (e.detail.key === "Enter" && (e.detail.metaKey || e.detail.ctrlKey)) {
                    e.preventDefault();
                    answerIt();
                  }
                }}
                ariaLabel="Search or ask"
                placeholder={client ? `Search or ask about ${client}` : "Search your meetings, or ask a question"}
                clearAriaLabel="Clear"
              />
              {streaming
                ? <Button key="stop" ref={press} onClick={stop}>Stop</Button>
                : <Button key="answer" ref={press} variant="primary" disabled={!query} onClick={answerIt}>Answer</Button>}
            </div>
            <SpaceBetween direction="horizontal" size="xs" alignItems="center">
              <SegmentedControl
                label="Search by"
                selectedId={mode}
                options={[{ id: "words", text: "Keyword" }, { id: "meaning", text: "Meaning" }]}
                onChange={({ detail }) => setMode(detail.selectedId as Mode)}
              />
              <Select
                ariaLabel="Client"
                selectedOption={client ? { value: client, label: client } : ALL_CLIENTS}
                onChange={({ detail }) => { setClient(detail.selectedOption.value ?? ""); setProject(""); }}
                options={[ALL_CLIENTS, ...clients.map((c) => ({ value: c, label: c }))]}
                filteringType={clients.length > 10 ? "auto" : "none"}
              />
              <Select
                ariaLabel="Project"
                disabled={!projects.length}
                selectedOption={project ? { value: project, label: project } : ALL_PROJECTS}
                onChange={({ detail }) => setProject(detail.selectedOption.value ?? "")}
                options={[ALL_PROJECTS, ...projects.map((p) => ({ value: p, label: p }))]}
              />
              {mode === "words" && (
                <Toggle checked={spoken} onChange={({ detail }) => setSpoken(detail.checked)}>
                  Search inside transcripts
                </Toggle>
              )}
            </SpaceBetween>
            <Box color="text-body-secondary">
              {mode === "words"
                ? "Finds the exact words in titles, summaries, action items, decisions and requirements."
                : "Finds what means the same in other words, in indexed meetings and knowledge folder documents."}
              {" "}Searching is free. An answer is one AI call.
            </Box>
            {offer && (
              <Status type="info">
                This reads like a question. Press <strong>Answer</strong> to
                have the AI answer it from your meetings.
              </Status>
            )}
          </SpaceBetween>
        </Container>
        {answers.length > 0 && (
          <AnswerList answers={answers} onOpenSession={onOpenSession} onClear={clear} />
        )}
        {mode === "words" ? (
          <ByWords
            sessions={sessions}
            of={{ query, client, project }}
            spoken={spoken}
            onSpoken={() => setSpoken(true)}
            onOpenSession={onOpenSession}
          />
        ) : <ByMeaning of={{ query, client, project }} onOpenSession={onOpenSession} />}
      </SpaceBetween>
    </ContentLayout>
  );
}

function ByWords({ sessions, of: { query, client, project }, spoken, onSpoken, onOpenSession }: {
  sessions: SessionSummary[];
  of: Scope;
  spoken: boolean;
  onSpoken: () => void;
  onOpenSession: OpenMeeting;
}) {
  const scope = useMemo(() => sessions.filter((s) =>
    (!client || same(s.client, client)) && (!project || same(s.project, project))),
  [sessions, client, project]);
  const { missed } = useMemo(() => findWords(scope, query), [scope, query]);
  const { texts, reading } = useTranscripts(spoken ? missed : NONE);
  const { hits } = useMemo(() => findWords(scope, query, spoken ? texts : {}), [scope, query, spoken, texts]);
  const unread = spoken ? missed.filter((m) => texts[m.session_id] === null).length : 0;
  if (!query) return null;
  return (
    <SpaceBetween size="m">
      {reading && <Status type="loading">Reading the transcripts</Status>}
      {unread > 0 && (
        <Status type="warning">
          {counted(unread, ["transcript", "transcripts"])} could not be read.
        </Status>
      )}
      <DataTable<WordHit>
        id="knowledge"
        section
        title="Found"
        description={`In ${counted(scope.length, ["meeting", "meetings"])}`}
        noun={["match", "matches"]}
        items={hits}
        rowId={(h) => h.meeting.session_id}
        loading={reading && !hits.length}
        pageKey={[query, client, project].join("|")}
        plainWhenShort
        empty={spoken
          ? `Nothing with "${query}", nor in the transcripts. Search by meaning finds other words for it.`
          : `Nothing with "${query}".`}
        actions={!spoken && !hits.length && missed.length > 0 && (
          <Button onClick={onSpoken}>Search inside transcripts</Button>
        )}
        columns={[
          {
            id: "meeting",
            header: "Meeting",
            isRowHeader: true,
            minWidth: 200,
            cell: ({ meeting, transcript }) => (
              <>
                <MeetingLink id={meeting.session_id} name={meeting.display_name} onOpen={onOpenSession} />
                {transcript && <>{" "}<Badge>Transcript</Badge></>}
              </>
            ),
          },
          { id: "snippet", header: "What it says", minWidth: 280, whole: true, rank: 1, cell: (h) => h.snippet },
          { id: "date", header: "Date", cell: (h) => day(h.meeting.started_at) },
        ]}
      />
    </SpaceBetween>
  );
}

const strength = (n: number) => (n >= 0.7 ? "green" : n >= 0.5 ? "blue" : "grey");

function ByMeaning({ of: { query, client, project }, onOpenSession }: {
  of: Scope; onOpenSession: OpenMeeting;
}) {
  // A new object asks again, for the same words too.
  const [asked, setAsked] = useState<Scope | null>(null);
  useEffect(() => {
    const later = setTimeout(
      () => setAsked(query ? { query, client, project } : null), query ? PAUSE_MS : 0);
    return () => clearTimeout(later);
  }, [query, client, project]);
  const got = useAnswer(asked, (a) =>
    api.semanticSearch(a.query, FOUND_AT_MOST, a.client || undefined, a.project || undefined)
      .then((r) => r.results));
  const index = useLoaded(() => api.searchIndexStatus());
  const meetings = index.data?.indexed_sessions;

  if (!query) return null;
  if (got.error) {
    return (
      <Alerted header="The search did not work">
        <SpaceBetween size="s">
          <div>{got.error}</div>
          <Button onClick={() => setAsked(asked && { ...asked })}>Try again</Button>
        </SpaceBetween>
      </Alerted>
    );
  }
  return (
    <DataTable<SemanticSearchResult>
      id="knowledge"
      section
      title="Found"
      description={meetings === undefined ? undefined
        : `The nearest in ${counted(meetings, ["indexed meeting", "indexed meetings"])} and your documents`}
      noun={["match", "matches"]}
      items={got.answer ?? []}
      rowId={(r) => (r.source === "document" ? `${r.doc_path}|${r.text}` : `${r.session_id}|${r.start_s}`)}
      loading={!got.answer}
      pageKey={[query, client, project].join("|")}
      plainWhenShort
      empty="Nothing found. Try other words, or see in Settings, under Search index, whether your meetings are indexed."
      columns={[
        {
          id: "from",
          header: "From",
          isRowHeader: true,
          minWidth: 200,
          // A document has no meeting to open.
          cell: (r) => (r.source === "document" ? (
            <SpaceBetween size="xxs">
              <span>{r.doc_name || "Untitled document"} <Badge>Document</Badge></span>
              <Box variant="small">{r.client || "No client"}, <span className="path">{r.doc_path}</span></Box>
            </SpaceBetween>
          ) : (
            <SpaceBetween size="xxs">
              <MeetingLink id={r.session_id} name={r.display_name} onOpen={onOpenSession} />
              <Box variant="small">{day(r.started_at)}, {clock(r.start_s)} to {clock(r.end_s)}</Box>
            </SpaceBetween>
          )),
        },
        { id: "text", header: "What it says", minWidth: 280, whole: true, rank: 1, cell: (r) => r.text },
        {
          id: "match",
          header: "Match",
          width: 110,
          cell: (r) => <Badge color={strength(r.similarity)}>{Math.round(r.similarity * 100)}%</Badge>,
        },
      ]}
    />
  );
}
