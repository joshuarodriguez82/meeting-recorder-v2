"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import { clock } from "@/lib/elapsed";
import { speakerName, speakerTurns, type LiveSegment } from "@/lib/live-transcript";
import { Status } from "@/components/common/status";

const COLORS = 6;

/** Which colour a speaker has: the order in which they were first heard. */
export function voices(segments: readonly LiveSegment[]): Map<string, number> {
  const out = new Map<string, number>();
  for (const s of segments) {
    if (s.speaker === "them" && s.speaker_label && !out.has(s.speaker_label)) {
      out.set(s.speaker_label, out.size % COLORS);
    }
  }
  return out;
}

export function Who({ seg, known }: { seg: LiveSegment; known: Map<string, number> }) {
  const name = speakerName(seg);
  if (!name) return null;
  const voice = seg.speaker === "them" ? known.get(seg.speaker_label ?? "") ?? "them" : seg.speaker;
  return <span className="who" data-voice={voice}>{name}</span>;
}

/** The call as it is said, following along unless scrolled up. */
export const TranscriptPanel = memo(function TranscriptPanel({ segments, connected }: {
  segments: LiveSegment[];
  connected: boolean;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [following, setFollowing] = useState(true);
  const turns = useMemo(() => speakerTurns(segments), [segments]);
  const known = useMemo(() => voices(segments), [segments]);

  useEffect(() => {
    const el = scroller.current;
    if (following && el) el.scrollTop = el.scrollHeight;
  }, [segments, following]);

  return (
    <Container
      fitHeight
      header={(
        <Header
          variant="h2"
          description={connected
            ? <Status type="success">Live</Status> : <Status type="loading">Connecting</Status>}
          actions={!following && (
            <Button iconName="arrow-down" onClick={() => setFollowing(true)}>Latest</Button>
          )}
        >
          Live transcript
        </Header>
      )}
      footer={(
        <Box variant="small">
          A preview. You is your microphone, Them is everyone else. The final
          transcript, with speakers, is made after the call.
        </Box>
      )}
    >
      <div
        ref={scroller}
        className="call-scroll"
        role="log"
        aria-live="off"
        aria-label="Live transcript"
        tabIndex={0}
        onScroll={(e) => {
          const el = e.currentTarget;
          // Close to the end counts: touchpads overshoot.
          setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
        }}
      >
        {!turns.length && (
          <Box color="text-body-secondary">
            {connected
              ? "Listening. The first words show a few seconds after someone speaks."
              : "Connecting to the recorder"}
          </Box>
        )}
        {turns.map((t, i) => (
          <div key={i} className="turn">
            <time>{clock(t.start)}</time>
            <div><Who seg={t} known={known} /> {t.text}</div>
          </div>
        ))}
      </div>
    </Container>
  );
});
