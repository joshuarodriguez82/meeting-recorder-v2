"use client";

import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { citedInline, SourceList, sourceNames } from "@/components/common/cited";
import { CopyButton } from "@/components/common/copy-button";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";
import type { Answer } from "./use-answers";

export function AnswerList({ answers, onOpenSession, onClear }: {
  answers: Answer[];
  onOpenSession: OpenMeeting;
  onClear: () => void;
}) {
  return (
    <Container
      header={(
        <Header
          variant="h2"
          actions={<Button disabled={answers[0]?.state === "streaming"} onClick={onClear}>Clear</Button>}
        >
          {answers.length === 1 ? "Answer" : "Answers"}
        </Header>
      )}
      footer={(
        <Box variant="small">
          Written by AI from what your indexed meetings and documents say.
          Open a source to check it.
        </Box>
      )}
    >
      <SpaceBetween size="l">
        {answers.map((a) => (
          <SpaceBetween key={a.id} size="s">
            <Box fontWeight="bold">{a.question}</Box>
            {a.text && <Prose markdown={a.text} inline={citedInline(sourceNames(a.sources), onOpenSession)} />}
            {a.state === "streaming" && <Status type="loading">Reading your meetings</Status>}
            {a.error && <div role="alert"><Status type="error">{a.error}</Status></div>}
            {a.state === "done" && !a.error && !a.text && <Status type="stopped">Stopped</Status>}
            {a.sources.length > 0 && <SourceList sources={a.sources} onOpen={onOpenSession} />}
            {a.state === "done" && a.text && <CopyButton text={a.text} />}
          </SpaceBetween>
        ))}
      </SpaceBetween>
    </Container>
  );
}
