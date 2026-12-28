/**
 * Applying one message from /recording/transcript/stream to the live
 * transcript on screen.
 *
 * Most messages are new segments. Two are corrections to what is
 * already shown (backend/core/live_transcriber.py):
 *
 *  - `retract` — segments to withdraw. The same speech was heard by both
 *    the microphone and system audio (speakers into the mic, or the
 *    user's voice routed into system audio) and transcribed twice, as
 *    two people saying the same words at once. The quieter copy is the
 *    leak (backend/core/live_dedup.py); when it was already on screen,
 *    it is withdrawn here.
 *  - `relabel` — every line under one speaker label belongs under
 *    another: the live speaker tracker found two labels to be one
 *    person (backend/core/live_speakers.py).
 *
 * Pure, so it is testable without a DOM (see vitest.config.ts).
 */

export type LiveSegment = {
  id?: number;
  start: number;
  end: number;
  text: string;
  speaker?: "you" | "them" | "room";
  speaker_label?: string;
};

export type LiveRetract = { type: "retract"; ids: number[] };
export type LiveRelabel = { type: "relabel"; from: string; to: string };
export type LiveMessage = LiveSegment | LiveRetract | LiveRelabel;

function isRetract(m: LiveMessage): m is LiveRetract {
  return (m as LiveRetract).type === "retract";
}

function isRelabel(m: LiveMessage): m is LiveRelabel {
  return (m as LiveRelabel).type === "relabel";
}

/** The segment list after one stream message. Returns `prev` itself
 *  when nothing changed, so React skips the re-render. */
export function applyLiveMessage<S extends LiveSegment>(
  prev: S[],
  msg: LiveMessage,
): S[] {
  if (isRetract(msg)) {
    const drop = new Set(msg.ids);
    const next = prev.filter((s) => s.id === undefined || !drop.has(s.id));
    return next.length === prev.length ? prev : next;
  }
  if (isRelabel(msg)) {
    if (!prev.some((s) => s.speaker_label === msg.from)) return prev;
    return prev.map((s) =>
      s.speaker_label === msg.from ? { ...s, speaker_label: msg.to } : s,
    );
  }
  const seg = msg as S;
  // The history hydrate on mount can overlap the first stream events;
  // an id (or, from an older backend, start/end/text) identifies a
  // repeat. Bounded to the recent tail so appends stay O(1).
  const tail = prev.slice(-50);
  const dup = tail.some((s) =>
    s.id !== undefined && seg.id !== undefined
      ? s.id === seg.id
      : s.start === seg.start && s.end === seg.end && s.text === seg.text,
  );
  return dup ? prev : [...prev, seg];
}

/** A pause this long starts a new paragraph. Pieces of speech arrive with
 *  every gap between two sentences, so a shorter one would give a row per
 *  sentence, and a much longer one runs separate points together. */
const PAUSE_S = 3;

/** One paragraph per turn, for reading. It starts when the turn did. */
export function speakerTurns<S extends LiveSegment>(segments: readonly S[]): S[] {
  const out: S[] = [];
  for (const seg of segments) {
    const last = out[out.length - 1];
    if (last && last.speaker === seg.speaker
      && (last.speaker_label || "") === (seg.speaker_label || "")
      && seg.start - last.end < PAUSE_S) {
      last.text = `${last.text} ${seg.text}`.replace(/\s+/g, " ").trim();
      last.end = seg.end;
    } else {
      out.push({ ...seg });
    }
  }
  return out;
}

/** Who is speaking, in a word. A voice the app can tell apart has its own
 *  name; everyone else on the call is "Them". "" from older backends. */
export function speakerName(seg: Pick<LiveSegment, "speaker" | "speaker_label">): string {
  switch (seg.speaker) {
    case "you": return "You";
    case "room": return "Room";
    case "them": return seg.speaker_label || "Them";
    default: return "";
  }
}

const CONTEXT_CHARS = 8000;

/** The call so far as text for a question about it: the latest part, as
 *  that is what people ask about. */
export function askContext(segments: readonly LiveSegment[], clock: (s: number) => string): string {
  const text = segments
    .map((s) => `[${s.speaker?.toUpperCase() ?? "?"} ${clock(s.start)}] ${s.text}`).join("\n");
  return text.length > CONTEXT_CHARS ? `…\n${text.slice(-CONTEXT_CHARS)}` : text;
}

/** `text` split around each `needle`, for marking them. */
export function findParts(text: string, needle: string): { text: string; hit: boolean }[] {
  if (!needle) return [{ text, hit: false }];
  const escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.split(new RegExp(`(${escaped})`, "gi"))
    .map((part, i) => ({ text: part, hit: i % 2 === 1 })).filter((p) => p.text);
}
