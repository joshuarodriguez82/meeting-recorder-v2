"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { applyLiveMessage, type LiveMessage, type LiveSegment } from "@/lib/live-transcript";

const TRIES = 3;

/**
 * What was said so far in the recording, as it is said.
 *
 * What came before this screen was opened is fetched, and the rest
 * arrives over a stream, corrections included. This is a preview: the
 * transcript that is kept is made from the audio afterwards.
 */
export function useLiveTranscript(recording: boolean) {
  const [segments, setSegments] = useState<LiveSegment[]>([]);
  const [connected, setConnected] = useState(false);
  // Null until Settings has said, so nothing flashes for those who have
  // it off.
  const [enabled, setEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    if (!recording) return;
    let live = true;
    api.getSettings()
      .then((s) => { if (live) setEnabled(s.live_transcription_enabled); })
      // The backend is busy. Trying costs nothing.
      .catch(() => { if (live) setEnabled(true); });
    api.transcriptHistory()
      .then((r) => {
        // Pieces of the stream can be here first.
        if (live && r.segments?.length) {
          setSegments((now) => now.reduce(applyLiveMessage<LiveSegment>, r.segments as LiveSegment[]));
        }
      })
      .catch(() => { /* nothing recorded yet, or it just stopped */ });
    return () => {
      live = false;
      setSegments([]);
      setEnabled(null);
    };
  }, [recording]);

  useEffect(() => {
    if (!recording || !enabled) return;
    let live = true;
    let failures = 0;
    let stream: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const connect = async () => {
      // The port is picked at start-up, and a stream sends no headers, so
      // the token rides in the address.
      const [base, authQ] = await Promise.all([api.getBaseUrl(), api.authQuery()]);
      if (!live) return;
      stream = new EventSource(`${base}/recording/transcript/stream${authQ}`);
      stream.onopen = () => { failures = 0; setConnected(true); };
      stream.onmessage = (e) => {
        try {
          const message: LiveMessage = JSON.parse(e.data);
          setSegments((now) => applyLiveMessage(now, message));
        } catch { /* not one of ours */ }
      };
      stream.addEventListener("done", () => { stream?.close(); setConnected(false); });
      stream.onerror = () => {
        stream?.close();
        setConnected(false);
        failures += 1;
        // The shell brings a crashed backend back within seconds.
        if (live && failures <= TRIES) timer = setTimeout(connect, 500 * 2 ** failures);
      };
    };
    void connect();
    return () => {
      live = false;
      clearTimeout(timer);
      stream?.close();
      setConnected(false);
    };
  }, [recording, enabled]);

  return { segments, connected, enabled };
}

export type LiveTranscript = ReturnType<typeof useLiveTranscript>;
