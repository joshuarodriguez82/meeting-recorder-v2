"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type QASource } from "@/lib/api";
import { clock } from "@/lib/elapsed";
import { askContext, findParts, type LiveSegment } from "@/lib/live-transcript";
import { Prose } from "@/components/common/prose";
import { Status } from "@/components/common/status";
import { voices, Who } from "./transcript-panel";

type Where = "find" | "ask" | "past";

const PLACE: Record<Where, { placeholder: string; hint: string }> = {
  find: {
    placeholder: "Find a phrase in this call",
    hint: "Looks through the live transcript at once. No AI call.",
  },
  ask: {
    placeholder: "Ask about what was said in this call",
    hint: "The AI answers from the latest part of the live transcript.",
  },
  past: {
    placeholder: "What did we tell Acme about pricing last quarter?",
    hint: "The AI answers from your indexed meetings and names its sources.",
  },
};

/** Look something up without leaving the call. */
export function FindPanel({ segments }: { segments: LiveSegment[] }) {
  const [where, setWhere] = useState<Where>("find");
  const [query, setQuery] = useState("");
  const [found, setFound] = useState("");
  const [asked, setAsked] = useState("");
  const [answer, setAnswer] = useState("");
  const [sources, setSources] = useState<QASource[]>([]);
  const [state, setState] = useState<"idle" | "streaming" | "done">("idle");
  const [error, setError] = useState<string | null>(null);
  const request = useRef<{ abort: () => void } | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const streaming = state === "streaming";
  const known = useMemo(() => voices(segments), [segments]);
  const matches = useMemo(() => (found
    ? segments.filter((s) => s.text.toLowerCase().includes(found.toLowerCase())) : []),
  [segments, found]);

  const change = (next: Where) => {
    setWhere(next);
    if (next === where) return;
    // An answer about one place is not an answer about the other.
    request.current?.abort();
    setAsked("");
    setAnswer("");
    setSources([]);
    setError(null);
    setState("idle");
  };
  const submit = () => {
    const q = query.trim();
    if (!q || streaming) return;
    if (where === "find") { setFound(q); return; }
    request.current?.abort();
    setAsked(q);
    setAnswer("");
    setSources([]);
    setError(null);
    setState("streaming");
    const on = {
      onText: (t: string) => setAnswer((now) => now + t),
      onDone: () => setState("done"),
      onError: (m: string) => { setError(m); setState("done"); },
    };
    request.current = where === "ask"
      ? api.qaInlineStream({ query: q, context: askContext(segments, clock) }, on)
      : api.qaStream({ query: q }, { ...on, onSources: setSources });
  };
  const stop = () => { request.current?.abort(); setState("done"); };

  return (
    <Container header={<Header variant="h2">Look something up</Header>}>
      <SpaceBetween size="s">
        <SegmentedControl
          label="Where to look"
          selectedId={where}
          options={[
            { id: "find", text: "Find in this call" },
            { id: "ask", text: "Ask about this call" },
            { id: "past", text: "Past meetings" },
          ]}
          onChange={({ detail }) => change(detail.selectedId as Where)}
        />
        <form className="ask-row" onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <Input
            type="search"
            value={query}
            onChange={({ detail }) => {
              setQuery(detail.value);
              if (!detail.value) setFound("");
            }}
            ariaLabel={PLACE[where].placeholder}
            placeholder={PLACE[where].placeholder}
            clearAriaLabel="Clear"
          />
          {/* Two buttons and not one that changes: that one would still
              send the form with the click that stopped it. */}
          {streaming
            ? <Button key="stop" formAction="none" onClick={stop}>Stop</Button>
            : <Button key="ask" formAction="submit" disabled={!query.trim()}>{where === "find" ? "Find" : "Ask"}</Button>}
        </form>
        {where === "find" ? (
          <>
            {!found && <Box color="text-body-secondary">{PLACE.find.hint}</Box>}
            {found && (
              <Box fontWeight="bold">
                {matches.length
                  ? `${matches.length} match${matches.length === 1 ? "" : "es"} for "${found}"`
                  : `Nothing with "${found}" in ${segments.length} lines so far. New ones are looked through as they come.`}
              </Box>
            )}
            {matches.length > 0 && (
              <div className="found">
                {matches.map((s, i) => (
                  <div key={i} className="turn">
                    <time>{clock(s.start)}</time>
                    <div>
                      <Who seg={s} known={known} />{" "}
                      {findParts(s.text, found).map((p, k) =>
                        (p.hit ? <mark key={k}>{p.text}</mark> : p.text))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        ) : (
          <>
            {!asked && <Box color="text-body-secondary">{PLACE[where].hint}</Box>}
            {asked && <Box fontWeight="bold">{asked}</Box>}
            {answer && <Prose markdown={answer} />}
            {streaming && (
              <Status type="loading">
                {where === "ask" ? "Reading the call" : "Searching your meetings"}
              </Status>
            )}
            {error && <Status type="error">{error}</Status>}
            {sources.length > 0 && (
              <div>
                <Box variant="awsui-key-label">Sources</Box>
                <ul className="plain-list">
                  {sources.map((s) => (
                    <li key={`${s.session_id}-${s.start_s}`}>
                      {s.display_name || "Untitled"}, at {clock(s.start_s)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </SpaceBetween>
    </Container>
  );
}
