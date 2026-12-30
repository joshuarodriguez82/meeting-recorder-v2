/**
 * Client for the Python FastAPI backend sidecar.
 *
 * Port is dynamic: the Tauri shell picks a free port at startup
 * (lib.rs::pick_free_port), passes it to Python via the
 * MEETING_RECORDER_PORT env var, and exposes it to JS via the
 * `get_backend_port` Tauri command. The first call to getBaseUrl()
 * resolves it once and caches forever. Falls back to 17645 only when
 * running outside Tauri (e.g. plain `npm run dev` against a manually
 * started backend), since `invoke` won't be available there.
 */

let _baseUrlPromise: Promise<string> | null = null;

export function getBaseUrl(): Promise<string> {
  if (_baseUrlPromise) return _baseUrlPromise;
  _baseUrlPromise = (async () => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const port = await invoke<number>("get_backend_port");
      return `http://127.0.0.1:${port}`;
    } catch {
      return "http://127.0.0.1:17645";
    }
  })();
  return _baseUrlPromise;
}

/**
 * Per-launch shared secret between the Tauri shell, the Python sidecar,
 * and this frontend (lib.rs::generate_backend_token). 127.0.0.1 is not
 * an auth boundary — any browser tab on the machine can reach the
 * sidecar's port — so every request must present this token. Resolved
 * once and cached, same lifecycle as the port. Empty string outside
 * Tauri (plain `npm run dev`), where the manually-started backend has
 * no MEETING_RECORDER_TOKEN env var and runs with auth disabled.
 */
let _authTokenPromise: Promise<string> | null = null;

function getAuthToken(): Promise<string> {
  if (_authTokenPromise) return _authTokenPromise;
  _authTokenPromise = (async () => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      return await invoke<string>("get_backend_token");
    } catch {
      return "";
    }
  })();
  return _authTokenPromise;
}

/**
 * `?token=...` (or `&token=...`) suffix for endpoints consumed without
 * request headers: EventSource and <audio>/<img> `src` URLs. Everything
 * that goes through fetch should use the Authorization header instead —
 * query strings end up in uvicorn's access log on the user's machine.
 */
export async function authQuery(hasQuery = false): Promise<string> {
  const token = await getAuthToken();
  if (!token) return "";
  return `${hasQuery ? "&" : "?"}token=${encodeURIComponent(token)}`;
}

/** Authorization header for the fetch paths (request + the SSE POSTs). */
export async function authHeaders(): Promise<Record<string, string>> {
  const token = await getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/**
 * RFC 7807 Problem Details — what the backend returns on every error
 * path now (see backend/server.py). `type` is a stable URI identifying
 * the error class so callers can branch on it without string-matching
 * `detail`. Extensions like `errors` (validation) and
 * `exception_class` (unhandled) ride alongside the standard fields.
 */
export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  detail?: string;
  instance?: string;
  // Class-specific extensions are permitted by RFC 7807 §3.2; surface
  // them through index access rather than enumerating each one.
  [extension: string]: unknown;
}

/** Error type the api.* helpers throw on non-2xx responses. Carries
 * the parsed Problem document so callers that want to show field-level
 * validation errors or branch on `problem.type` can do so. */
export class ApiError extends Error {
  status: number;
  problem?: ProblemDetail;
  constructor(message: string, status: number, problem?: ProblemDetail) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.problem = problem;
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const baseUrl = await getBaseUrl();
  const res = await fetch(`${baseUrl}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(await authHeaders()),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const ct = res.headers.get("content-type") || "";
    const bodyText = await res.text().catch(() => "");
    if (ct.includes("application/problem+json") && bodyText) {
      try {
        const problem = JSON.parse(bodyText) as ProblemDetail;
        const detail = problem.detail || "";
        const msg = detail
          ? `${problem.title}: ${detail}`
          : problem.title || `${res.status}`;
        throw new ApiError(msg, res.status, problem);
      } catch (e) {
        if (e instanceof ApiError) throw e;
        // JSON.parse failed — fall through to the plain-text path.
      }
    }
    throw new ApiError(
      `${res.status}: ${bodyText || res.statusText}`, res.status);
  }
  return res.json();
}

// Bare-bones SSE event parser. The browser EventSource API does this
// for us — but EventSource is GET-only, and the QA endpoint is POST
// because the body can be 100s of bytes (query + filters). So we
// reimplement just enough to walk SSE event blocks.
//
// SSE format per spec: each event is a sequence of "field: value\n"
// lines, terminated by a blank line. Recognised fields here: `event`
// (defaults to "message" if absent) and `data`. Multi-line `data` is
// concatenated with newlines, but our backend never emits that — every
// event has a single data line, so we just take the first.
export function parseSSEEvent(raw: string): { eventName: string; data: string } | null {
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith(":")) continue;       // comment / heartbeat
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trim());
    }
  }
  if (dataLines.length === 0 && eventName === "message") return null;
  return { eventName, data: dataLines.join("\n") };
}
