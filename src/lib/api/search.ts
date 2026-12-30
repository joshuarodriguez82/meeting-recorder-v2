import { authHeaders, getBaseUrl, parseSSEEvent, request } from "./client";

// One retrieved chunk that the QA endpoint sent the LLM as context.
// Same shape as a semantic search hit, with the addition that the QA
// view renders these in a sources panel under the streamed answer.
// /search/semantic returns a union of two hit shapes (see
// backend/services/search_service.py SearchService.search, ~line 265):
// a session-transcript-chunk hit, or a Knowledge Folder document-chunk
// hit. They are NOT interchangeable — a document hit has no
// session_id/display_name/started_at/start_s/end_s, so treating one as
// a session (as the frontend used to) renders it as a broken,
// unopenable "Untitled" session row.
//
// `source` is optional on the session variant for backward
// compatibility: it's an additive field per the backend comment, so an
// older backend that predates it should still be treated as a session
// hit. Every OTHER session field stays required — widening them to
// optional would just move today's bug into the type system instead
// of fixing it.
export interface SemanticSessionResult {
  source?: "session";
  session_id: string;
  display_name: string;
  started_at: string;
  client: string;
  project: string;
  start_s: number;
  end_s: number;
  text: string;
  similarity: number;
}

export interface SemanticDocumentResult {
  source: "document";
  doc_name: string;
  doc_path: string;
  client: string;
  text: string;
  similarity: number;
}

export type SemanticSearchResult = SemanticSessionResult | SemanticDocumentResult;

export const searchApi = {
  // ── Semantic search ───────────────────────────────────────────────
  semanticSearch: (
    query: string,
    top_k: number = 10,
    client?: string,
    project?: string,
  ) =>
    request<{
      query: string;
      results: SemanticSearchResult[];
    }>("/search/semantic", {
      method: "POST",
      body: JSON.stringify({ query, top_k, client, project }),
    }),
  searchIndexStatus: () =>
    request<{
      available: boolean;
      total_sessions: number;
      indexed_sessions: number;
      model_id: string;
    }>("/search/index/status"),
  embedSession: (session_id: string) =>
    request<{ embedded: boolean; session_id: string }>(
      `/sessions/${session_id}/embed`,
      { method: "POST" },
    ),
  searchIndexBackfill: (limit: number = 50) =>
    request<{
      embedded: string[];
      embedded_count: number;
      remaining: number;
    }>(`/search/index/backfill?limit=${limit}`, { method: "POST" }),
  // ── Cross-meeting Q&A ─────────────────────────────────────────────
  // POST + SSE so we need fetch + ReadableStream parsing (EventSource
  // only supports GET). Returns an abort handle so the caller can cancel
  // a long-running answer mid-stream when the user clicks Stop or
  // navigates away.
  qaStream: (
    body: { query: string; top_k?: number; client?: string; project?: string },
    handlers: {
      onSources: (sources: SemanticSearchResult[]) => void;
      onText: (text: string) => void;
      onDone: () => void;
      onError: (msg: string) => void;
    },
  ): { abort: () => void } => {
    const controller = new AbortController();
    (async () => {
      try {
        const res = await fetch(`${await getBaseUrl()}/qa/stream`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(await authHeaders()),
          },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (!res.ok) {
          const text = await res.text().catch(() => `${res.status}`);
          handlers.onError(text);
          return;
        }
        if (!res.body) {
          handlers.onError("No stream body");
          return;
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        // Buffer accumulates raw SSE text until we have at least one
        // full event (terminated by a blank line, per spec).
        let buf = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          // Walk forward; an event is everything up to the next "\n\n".
          let split: number;
          while ((split = buf.indexOf("\n\n")) !== -1) {
            const raw = buf.slice(0, split);
            buf = buf.slice(split + 2);
            const event = parseSSEEvent(raw);
            if (!event) continue;
            if (event.eventName === "sources") {
              try {
                handlers.onSources(JSON.parse(event.data));
              } catch { /* malformed */ }
            } else if (event.eventName === "done") {
              handlers.onDone();
              return;
            } else if (event.eventName === "error") {
              try {
                handlers.onError(JSON.parse(event.data).error || "Unknown error");
              } catch {
                handlers.onError(event.data || "Unknown error");
              }
              return;
            } else {
              // Default "message" event = text fragment chunk
              try {
                const payload = JSON.parse(event.data);
                if (payload.text) handlers.onText(payload.text);
              } catch { /* heartbeat or comment line */ }
            }
          }
        }
        handlers.onDone();
      } catch (e) {
        if ((e as DOMException)?.name === "AbortError") return;
        handlers.onError(e instanceof Error ? e.message : String(e));
      }
    })();
    return { abort: () => controller.abort() };
  },
  // ── In-call AI search (live transcript as context) ───────────────
  // Same SSE framing as qaStream but no `sources` event — the only
  // context is the inline blob the caller passes in.
  qaInlineStream: (
    body: { query: string; context: string },
    handlers: {
      onText: (text: string) => void;
      onDone: () => void;
      onError: (msg: string) => void;
    },
  ): { abort: () => void } => {
    const controller = new AbortController();
    (async () => {
      try {
        const res = await fetch(`${await getBaseUrl()}/qa/inline-stream`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(await authHeaders()),
          },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (!res.ok) {
          const text = await res.text().catch(() => `${res.status}`);
          handlers.onError(text);
          return;
        }
        if (!res.body) {
          handlers.onError("No stream body");
          return;
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buf = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          let split: number;
          while ((split = buf.indexOf("\n\n")) !== -1) {
            const raw = buf.slice(0, split);
            buf = buf.slice(split + 2);
            const event = parseSSEEvent(raw);
            if (!event) continue;
            if (event.eventName === "done") {
              handlers.onDone();
              return;
            } else if (event.eventName === "error") {
              try {
                handlers.onError(JSON.parse(event.data).error || "Unknown");
              } catch {
                handlers.onError(event.data || "Unknown error");
              }
              return;
            } else {
              try {
                const payload = JSON.parse(event.data);
                if (payload.text) handlers.onText(payload.text);
              } catch { /* heartbeat / comment */ }
            }
          }
        }
        handlers.onDone();
      } catch (e) {
        if ((e as DOMException)?.name === "AbortError") return;
        handlers.onError(e instanceof Error ? e.message : String(e));
      }
    })();
    return { abort: () => controller.abort() };
  },
};
