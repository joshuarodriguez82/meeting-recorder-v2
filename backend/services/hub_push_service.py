"""
AI Context Hub sync: push structured meeting outcomes and pull project context.

Modeled on `services/portal_push_service.py` so nothing runs on the
`record -> finalize -> process` hot path:

  - Transport: stateless Streamable HTTP JSON-RPC (`POST {hubUrl}/mcp`,
    `method: "tools/call"`), using a Hub Personal Access Token
    (`Authorization: Bearer <token>`). The Hub's `/api/*` endpoints
    require Cognito JWTs; `/mcp` is the sanctioned PAT endpoint.
  - Content: pushes ONLY Meeting Recorder's structured extraction
    (`record_session` with `kind="meeting"`, `create_task` for open
    action items, `save_memory` for decisions). Raw transcripts never
    leave the machine.
  - Credentials: the token lives in the OS keychain (`config/secrets.py`)
    under `context_hub_token::{scope}`. It never enters
    `context_hub_bindings.json`, logs, or exception strings.
  - Failure semantics:
      401 / 403 -> HubBindingBroken (marks binding broken; stops pushes
                   until re-bound).
      400 / 422 / MCP isError -> HubPermanent (not retried).
      429 / 5xx / network -> HubTransient (retried by HubPushWorker).
  - Inbound pull: `pull_project_context()` calls `get_context` for the
    bound `(workspace_id, project_id)` with a short in-memory TTL cache
    and degrades cleanly to "" on any error so Prep Brief and Live
    Co-Pilot are never disrupted when offline.
"""

from __future__ import annotations

import datetime
import itertools
import json
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import secrets
from utils.logger import get_logger

logger = get_logger(__name__)

BINDINGS_FILENAME = "context_hub_bindings.json"
_TOKEN_KEY_FMT = "context_hub_token::{scope}"  # noqa: S105  # nosec B105 - keychain entry name, not a secret
_HTTP_TIMEOUT_S = 30
_PULL_TIMEOUT_S = 2.5
_CONTEXT_CACHE_TTL_S = 300.0
_PULL_FAILURE_CACHE_TTL_S = 60.0
_MAX_PUSHED_HISTORY = 500
_MAX_TASKS_PER_SESSION = 20
_MAX_MEMORIES_PER_SESSION = 10
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WS_KIND_HEAD_RE = re.compile(r"^Workspace\b[^|\n]*\|\s*([a-zA-Z0-9_-]+)\s*\|", re.IGNORECASE)


class HubTransient(Exception):
    """Retryable: 429, 5xx, timeout, or network failure."""


class HubPermanent(Exception):
    """Not retryable: invalid payload, missing binding, or MCP tool error."""


class HubBindingBroken(Exception):
    """401 / 403: token rejected or revoked. Binding is marked broken."""


def scope_key(client_key: str, project_key: str = "") -> str:
    """Stable scope key shared with portal_push_service."""
    c = (client_key or "").strip().lower()
    p = (project_key or "").strip().lower()
    raw = f"{c}__{p}" if p else c
    return re.sub(r"[^A-Za-z0-9._-]+", "_", raw)


def _base_url_error(url: str) -> Optional[str]:
    if not url:
        return "no URL"
    if not (
        url.startswith("https://")
        or url.startswith("http://127.0.0.1")
        or url.startswith("http://localhost")
    ):
        return "URL must be https:// (or http://localhost for local dev)"
    return None


def parse_connection(text: str) -> Dict[str, str]:
    """Parse a Context Hub connection JSON block without echoing the token on error.

    Expected keys:
        {"hubUrl": "https://...", "workspaceId": "...",
         "projectId": "...", "token": "chub_..."}
    """
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", cleaned).strip()
    try:
        blob = json.loads(cleaned)
    except json.JSONDecodeError:
        raise ValueError(
            "invalid Context Hub connection block — paste valid JSON"
        )
    if not isinstance(blob, dict):
        raise ValueError("Context Hub connection block must be a JSON object")

    hub_url = str(blob.get("hubUrl") or blob.get("hub_url") or "").strip().rstrip("/")
    workspace_id = str(blob.get("workspaceId") or blob.get("workspace_id") or "").strip()
    project_id = str(blob.get("projectId") or blob.get("project_id") or "").strip()
    token = str(blob.get("token") or "").strip()

    missing = [
        k for k, v in (
            ("hubUrl", hub_url),
            ("workspaceId", workspace_id),
            ("projectId", project_id),
            ("token", token),
        )
        if not v
    ]
    if missing:
        raise ValueError(f"Context Hub connection block is missing {', '.join(missing)}")
    err = _base_url_error(hub_url)
    if err:
        raise ValueError(f"Context Hub hubUrl {err}")
    workspace_kind = str(
        blob.get("workspaceKind") or blob.get("workspace_kind") or ""
    ).strip().lower()
    return {
        "hub_url": hub_url,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "token": token,
        "workspace_kind": workspace_kind,
    }


def _to_iso_utc(dt: Any) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, str):
        s = dt.strip()
        return s or None
    if isinstance(dt, datetime.datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        else:
            dt = dt.astimezone(datetime.timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return None


def _extract_bullets(markdown: Optional[str], limit: int = 30) -> List[str]:
    if not markdown:
        return []
    lines: List[str] = []
    for raw in str(markdown).splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw).strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line[:500])
        if len(lines) >= limit:
            break
    return lines


def _build_session_payload(
    session: Any, workspace_id: str, project_id: str
) -> Dict[str, Any]:
    """Map Meeting Recorder's structured extraction to Hub `record_session` args."""
    title = (getattr(session, "display_name", "") or "").strip()
    sid = (getattr(session, "session_id", "") or "").strip()
    goal = (f"Meeting: {title}" if title else f"Meeting session {sid}")[:500]

    done = _extract_bullets(getattr(session, "summary", None), limit=30)
    if not done:
        done = [f"Recorded and processed meeting {title or sid}"[:500]]

    decisions: List[str] = []
    for d in getattr(session, "decisions_struct", None) or []:
        t = (getattr(d, "title", "") or "").strip()
        dec = (getattr(d, "decided", "") or "").strip()
        text = f"{t}: {dec}" if (t and dec) else (t or dec)
        if text:
            decisions.append(text[:500])
        if len(decisions) >= 20:
            break
    if not decisions:
        decisions = _extract_bullets(getattr(session, "decisions", None), limit=20)

    open_questions: List[str] = []
    for q in getattr(session, "open_questions", None) or []:
        if (getattr(q, "status", "open") or "open").lower() != "open":
            continue
        t = (getattr(q, "text", "") or "").strip()
        if t:
            open_questions.append(t[:500])
        if len(open_questions) >= 20:
            break

    next_steps: List[str] = []
    for item in getattr(session, "action_items_struct", None) or []:
        if (getattr(item, "status", "open") or "open").lower() != "open":
            continue
        t = (getattr(item, "text", "") or "").strip()
        owner = (getattr(item, "owner", "") or "").strip()
        if t:
            line = f"{owner}: {t}" if owner else t
            next_steps.append(line[:500])
        if len(next_steps) >= 20:
            break
    if not next_steps:
        next_steps = _extract_bullets(getattr(session, "action_items", None), limit=20)
    if not next_steps:
        next_steps = ["Review meeting outcomes and follow-ups"]

    args: Dict[str, Any] = {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "tool": "other",
        "kind": "meeting",
        "goal": goal,
        "done": done,
        "next_steps": next_steps,
    }
    if decisions:
        args["decisions"] = decisions
    if open_questions:
        args["open_questions"] = open_questions
    started = _to_iso_utc(getattr(session, "started_at", None))
    ended = _to_iso_utc(getattr(session, "ended_at", None))
    if started:
        args["started_at"] = started
    if ended:
        args["ended_at"] = ended
    if sid:
        args["links"] = [{"system": "other", "id": f"meeting-recorder:{sid}"}]
    return args


class HubPushService:
    """Per-scope Context Hub bindings, outbound sync, and inbound context pull."""

    def __init__(self, recordings_dir: Path, get_hub_url=None) -> None:
        self._dir = Path(recordings_dir)
        self._path = self._dir / BINDINGS_FILENAME
        self._lock = threading.Lock()
        self._get_hub_url = get_hub_url or (lambda: "")
        self._ctx_cache: Dict[str, Tuple[float, float, str]] = {}
        self._ctx_lock = threading.Lock()
        self._rpc_ids = itertools.count(1)

    # ── persistence ──────────────────────────────────────────────────

    def _read(self) -> Dict[str, Any]:
        try:
            return json.loads(self._path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                f"context hub bindings unreadable ({e}); treating as none"
            )
            return {}

    def _write(self, data: Dict[str, Any]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        fd = tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=self._dir, delete=False, suffix=".tmp"
        )
        with fd as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            tmp = Path(f.name)
        tmp.replace(self._path)

    # ── bindings ─────────────────────────────────────────────────────

    def bind(
        self,
        client_key: str,
        project_key: str = "",
        *,
        hub_url: str,
        workspace_id: str,
        project_id: str,
        token: str,
        workspace_name: str = "",
        project_name: str = "",
        workspace_kind: str = "",
        allow_shared: bool = False,
    ) -> Dict[str, Any]:
        if not (client_key or "").strip():
            raise ValueError("client is required")
        hub_url = (hub_url or "").strip().rstrip("/")
        err = _base_url_error(hub_url)
        if err:
            raise ValueError(f"hub_url {err}")
        if not (workspace_id or "").strip():
            raise ValueError("workspace_id is required")
        if not (project_id or "").strip():
            raise ValueError("project_id is required")
        if not (token or "").strip():
            raise ValueError("token is required")
        wk = (workspace_kind or "").strip().lower()
        if not allow_shared:
            if wk and wk != "personal":
                raise ValueError(
                    f"Refusing to bind a {wk} workspace without allow_shared=True — "
                    "meeting outcomes can carry customer or personal names."
                )
            verified_kind = self._verify_workspace_kind(
                hub_url, token.strip(), workspace_id.strip()
            )
            if verified_kind != "personal":
                if not verified_kind:
                    raise ValueError(
                        "Could not verify workspace kind from Context Hub — "
                        "refusing to bind without allow_shared=True."
                    )
                raise ValueError(
                    f"Refusing to bind a {verified_kind} workspace without allow_shared=True — "
                    "meeting outcomes can carry customer or personal names."
                )
            wk = verified_kind

        scope = scope_key(client_key, project_key)
        if not secrets.set_secret(_TOKEN_KEY_FMT.format(scope=scope), token.strip()):
            raise RuntimeError(
                "the OS keychain rejected the Context Hub token; binding was not created"
            )
        with self._lock:
            data = self._read()
            existing = data.get(scope) or {}
            existing_pushed = list(existing.get("pushed_sessions") or [])
            existing_steps = dict(existing.get("pushed_steps") or {})
            data[scope] = {
                "client": client_key.strip().lower(),
                "project": (project_key or "").strip().lower(),
                "hubUrl": hub_url,
                "workspaceId": workspace_id.strip(),
                "projectId": project_id.strip(),
                "workspaceName": (workspace_name or "").strip(),
                "projectName": (project_name or "").strip(),
                "workspaceKind": wk or "personal",
                "allowShared": bool(allow_shared),
                "boundAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "enabled": True,
                "broken": False,
                "broken_reason": "",
                "last_push_at": None,
                "last_push_result": None,
                "pushed_sessions": existing_pushed[-_MAX_PUSHED_HISTORY:],
                "pushed_steps": existing_steps,
            }
            self._write(data)
            entry = dict(data[scope])
        self.clear_context_cache()
        return entry

    def unbind(self, client_key: str, project_key: str = "") -> bool:
        scope = scope_key(client_key, project_key)
        secrets.set_secret(_TOKEN_KEY_FMT.format(scope=scope), "")
        with self._lock:
            data = self._read()
            existed = scope in data
            data.pop(scope, None)
            self._write(data)
        self.clear_context_cache()
        return existed

    def _resolve_scope(
        self, client_key: str, project_key: str = ""
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Look up exact (client, project) binding, falling back to client-level."""
        with self._lock:
            data = self._read()
        if (project_key or "").strip():
            exact = scope_key(client_key, project_key)
            if exact in data:
                return exact, data[exact]
        if (client_key or "").strip():
            client_only = scope_key(client_key, "")
            if client_only in data:
                return client_only, data[client_only]
        return None, None

    def binding_for(
        self, client_key: str, project_key: str = ""
    ) -> Optional[Dict[str, Any]]:
        _, binding = self._resolve_scope(client_key, project_key)
        return dict(binding) if isinstance(binding, dict) else None

    def bindings(self) -> Dict[str, Any]:
        with self._lock:
            return self._read()

    def bindings_with_token_state(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for scope, b in self.bindings().items():
            entry = dict(b) if isinstance(b, dict) else b
            if isinstance(entry, dict):
                entry["token_present"] = bool(
                    secrets.get_secret(_TOKEN_KEY_FMT.format(scope=scope))
                )
            out[scope] = entry
        return out

    def should_push(self, client_key: str, project_key: str = "") -> bool:
        scope, binding = self._resolve_scope(client_key, project_key)
        if not (scope and binding and binding.get("enabled") and not binding.get("broken")):
            return False
        return bool(secrets.get_secret(_TOKEN_KEY_FMT.format(scope=scope)))

    def _record_result(
        self,
        scope: str,
        *,
        ok: bool,
        note: str,
        broken: bool = False,
        session_id: Optional[str] = None,
    ) -> None:
        with self._lock:
            data = self._read()
            b = data.get(scope)
            if not b:
                return
            b["last_push_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            b["last_push_result"] = note[:300]
            if broken:
                b["broken"] = True
                b["broken_reason"] = note[:300]
            elif ok:
                b["broken"] = False
                b["broken_reason"] = ""
                if session_id:
                    pushed = list(b.get("pushed_sessions") or [])
                    if session_id not in pushed:
                        pushed.append(session_id)
                    b["pushed_sessions"] = pushed[-_MAX_PUSHED_HISTORY:]
                    steps = dict(b.get("pushed_steps") or {})
                    steps.pop(session_id, None)
                    b["pushed_steps"] = steps
            self._write(data)

    def _save_step_progress(
        self, scope: str, session_id: str, progress: Dict[str, Any]
    ) -> None:
        """Persist per-step progress so a 503 mid-push never duplicates
        already-created session/task/memory records on retry."""
        if not session_id:
            return
        with self._lock:
            data = self._read()
            b = data.get(scope)
            if not b:
                return
            steps = dict(b.get("pushed_steps") or {})
            steps[session_id] = {
                "session": bool(progress.get("session")),
                "tasks": list(progress.get("tasks") or []),
                "memories": list(progress.get("memories") or []),
            }
            b["pushed_steps"] = steps
            self._write(data)

    # ── MCP JSON-RPC transport ───────────────────────────────────────

    def _call_mcp_tool(
        self,
        hub_url: str,
        token: str,
        tool_name: str,
        arguments: Dict[str, Any],
        *,
        scope: Optional[str] = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> str:
        text, _ = self._call_mcp_tool_raw(
            hub_url, token, tool_name, arguments, scope=scope, timeout_s=timeout_s
        )
        return text

    def _call_mcp_tool_raw(
        self,
        hub_url: str,
        token: str,
        tool_name: str,
        arguments: Dict[str, Any],
        *,
        scope: Optional[str] = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> Tuple[str, Any]:
        rpc_id = next(self._rpc_ids)
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }).encode("utf-8")
        url = f"{hub_url}/mcp"
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {token}",
            },
        )
        try:
            # URL scheme is allow-listed (https / localhost http) before reaching here.
            with urllib.request.urlopen(  # noqa: S310  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
                req, timeout=timeout_s
            ) as resp:
                text = resp.read().decode("utf-8", "replace")
                status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                text = e.read().decode("utf-8", "replace")
            except Exception:
                text = ""
        except Exception as e:
            raise HubTransient(
                f"Context Hub unreachable: {self._redact(str(e), token)}"
            )

        detail = self._redact(text.strip()[:300], token)
        if status in (401, 403):
            if scope:
                self._record_result(
                    scope,
                    ok=False,
                    broken=True,
                    note=f"{status} — Context Hub token rejected; re-bind in Settings. {detail}",
                )
            raise HubBindingBroken(f"Context Hub token rejected ({status})")
        if status in (400, 404, 422):
            if scope:
                self._record_result(scope, ok=False, note=f"{status} — {detail}")
            raise HubPermanent(f"Context Hub rejected {tool_name} ({status}): {detail}")
        if status == 429 or status >= 500:
            if scope:
                self._record_result(
                    scope, ok=False, note=f"{status} — transient; will retry"
                )
            raise HubTransient(f"Context Hub returned {status}: {detail}")

        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as e:
            raise HubTransient(f"Context Hub returned invalid JSON: {e}")

        if isinstance(parsed.get("error"), dict):
            msg = self._redact(str(parsed["error"].get("message") or parsed["error"]), token)
            raise HubPermanent(f"Context Hub RPC error on {tool_name}: {msg[:300]}")

        result = parsed.get("result") or {}
        content = result.get("content") or []
        reply_text = "\n".join(
            str(c.get("text") or "") for c in content if isinstance(c, dict)
        ).strip()
        if result.get("isError"):
            safe = self._redact(reply_text[:300], token)
            if scope:
                self._record_result(scope, ok=False, note=f"tool error — {safe}")
            raise HubPermanent(f"Context Hub tool {tool_name} failed: {safe}")
        return reply_text, result.get("structuredContent")

    def _verify_workspace_kind(
        self, hub_url: str, token: str, workspace_id: str
    ) -> str:
        """Query the Hub via use_tool(get_workspace) and return lowercase kind,
        or '' when the Hub cannot be reached or kind cannot be parsed (fail closed)."""
        try:
            reply_text, structured = self._call_mcp_tool_raw(
                hub_url,
                token,
                "use_tool",
                {
                    "name": "get_workspace",
                    "arguments": {"workspace_id": workspace_id},
                },
                timeout_s=10.0,
            )
        except Exception as e:
            logger.warning(
                f"Context Hub workspace kind verification failed: "
                f"{self._redact(str(e), token)}"
            )
            return ""

        if isinstance(structured, dict):
            raw_kind = structured.get("kind")
            if not raw_kind and isinstance(structured.get("workspace"), dict):
                raw_kind = structured["workspace"].get("kind")
            if isinstance(raw_kind, str) and raw_kind.strip():
                return raw_kind.strip().lower()

        first_line = (reply_text or "").splitlines()[0] if reply_text else ""
        m = _WS_KIND_HEAD_RE.match(first_line.strip())
        if m:
            return m.group(1).strip().lower()
        return ""

    # ── outbound push ────────────────────────────────────────────────

    def push_session(self, session: Any, *, force: bool = False) -> Dict[str, Any]:
        """Push one processed session's structured outcomes to Context Hub."""
        client = (getattr(session, "client", "") or "").strip().lower()
        project = (getattr(session, "project", "") or "").strip().lower()
        sid = (getattr(session, "session_id", "") or "").strip()

        scope, binding = self._resolve_scope(client, project)
        if not scope or not binding or not binding.get("enabled"):
            raise HubPermanent("no enabled Context Hub binding for this scope")
        if binding.get("broken"):
            raise HubBindingBroken(
                binding.get("broken_reason") or "binding marked broken"
            )

        if not force and sid and sid in (binding.get("pushed_sessions") or []):
            return {
                "skipped": True,
                "reason": "already_pushed",
                "session_id": sid,
                "session_pushed": False,
                "tasks_created": 0,
                "memories_created": 0,
            }

        hub_url = (binding.get("hubUrl") or self._get_hub_url() or "").strip().rstrip("/")
        err = _base_url_error(hub_url)
        if err:
            raise HubPermanent(f"Context Hub URL {err}")

        token = secrets.get_secret(_TOKEN_KEY_FMT.format(scope=scope)) or ""
        if not token:
            raise HubPermanent(
                "no Context Hub token on this device — paste the connection block once to push from it"
            )

        ws_id = binding["workspaceId"]
        proj_id = binding["projectId"]

        raw_progress = (
            {} if force else dict((binding.get("pushed_steps") or {}).get(sid) or {})
        )
        progress: Dict[str, Any] = {
            "session": bool(raw_progress.get("session")),
            "tasks": list(raw_progress.get("tasks") or []),
            "memories": list(raw_progress.get("memories") or []),
        }

        session_pushed = False
        if not progress["session"]:
            session_args = _build_session_payload(session, ws_id, proj_id)
            self._call_mcp_tool(
                hub_url, token, "record_session", session_args, scope=scope
            )
            progress["session"] = True
            session_pushed = True
            self._save_step_progress(scope, sid, progress)

        tasks_created = 0
        open_items = [
            item for item in (getattr(session, "action_items_struct", None) or [])
            if (getattr(item, "status", "open") or "open").lower() == "open"
            and (getattr(item, "text", "") or "").strip()
        ][:_MAX_TASKS_PER_SESSION]
        for idx, item in enumerate(open_items):
            if idx in progress["tasks"]:
                continue
            title = (getattr(item, "text", "") or "").strip()
            task_args: Dict[str, Any] = {
                "workspace_id": ws_id,
                "project_id": proj_id,
                "title": title[:200],
                "status": "up_next",
                "tags": ["meeting-action"],
            }
            owner = (getattr(item, "owner", "") or "").strip()
            desc_parts = []
            if owner:
                desc_parts.append(f"Owner: {owner}")
            if sid:
                desc_parts.append(f"Source session: {sid}")
            if desc_parts:
                task_args["description"] = "\n".join(desc_parts)
            due = (getattr(item, "due", None) or "").strip()
            if due and _ISO_DATE_RE.match(due):
                task_args["due_date"] = due
            self._call_mcp_tool(hub_url, token, "create_task", task_args, scope=scope)
            progress["tasks"].append(idx)
            tasks_created += 1
            self._save_step_progress(scope, sid, progress)

        memories_created = 0
        valid_decs = [
            dec for dec in (getattr(session, "decisions_struct", None) or [])
            if (getattr(dec, "title", "") or "").strip()
            or (getattr(dec, "decided", "") or "").strip()
        ][:_MAX_MEMORIES_PER_SESSION]
        for idx, dec in enumerate(valid_decs):
            if idx in progress["memories"]:
                continue
            title = (getattr(dec, "title", "") or "").strip()
            decided = (getattr(dec, "decided", "") or "").strip()
            rationale = (getattr(dec, "rationale", "") or "").strip()
            body_parts = [p for p in (decided, f"Rationale: {rationale}" if rationale else "") if p]
            body = "\n".join(body_parts) or title
            mem_args: Dict[str, Any] = {
                "workspace_id": ws_id,
                "project_id": proj_id,
                "type": "decision",
                "title": (title or decided)[:200],
                "body": body[:4000],
                "tags": ["meeting-decision"],
            }
            self._call_mcp_tool(hub_url, token, "save_memory", mem_args, scope=scope)
            progress["memories"].append(idx)
            memories_created += 1
            self._save_step_progress(scope, sid, progress)

        note = (
            f"ok: session={sid} tasks={tasks_created} memories={memories_created}"
        )
        self._record_result(scope, ok=True, note=note, session_id=sid or None)
        logger.info(f"context hub push {scope}: {note}")
        return {
            "skipped": False,
            "session_id": sid,
            "session_pushed": session_pushed or progress["session"],
            "tasks_created": tasks_created,
            "memories_created": memories_created,
        }

    # ── inbound pull ─────────────────────────────────────────────────

    def clear_context_cache(self) -> None:
        with self._ctx_lock:
            self._ctx_cache.clear()

    def pull_project_context(
        self,
        client_key: str,
        project_key: str = "",
        *,
        query: str = "",
        max_chars: int = 4000,
    ) -> str:
        """Fetch project brief, open tasks, and recent decisions from Context Hub.

        Degrades to "" on any error (unbound, broken, missing token, offline)
        so Prep Brief and Live Co-Pilot never fail because the Hub is down.
        """
        scope, binding = self._resolve_scope(client_key, project_key)
        if not scope or not binding or not binding.get("enabled") or binding.get("broken"):
            return ""
        hub_url = (binding.get("hubUrl") or self._get_hub_url() or "").strip().rstrip("/")
        if _base_url_error(hub_url):
            return ""
        token = secrets.get_secret(_TOKEN_KEY_FMT.format(scope=scope)) or ""
        if not token:
            return ""

        cache_key = scope
        now = time.monotonic()
        with self._ctx_lock:
            cached = self._ctx_cache.get(cache_key)
            if cached and (now - cached[0]) < cached[1]:
                return cached[2]

        args: Dict[str, Any] = {
            "workspace_id": binding["workspaceId"],
            "project_id": binding["projectId"],
        }

        try:
            text = self._call_mcp_tool(
                hub_url, token, "get_context", args, timeout_s=_PULL_TIMEOUT_S
            )
        except Exception as e:
            logger.debug(f"Context Hub pull_project_context failed for {scope}: {e}")
            with self._ctx_lock:
                self._ctx_cache[cache_key] = (now, _PULL_FAILURE_CACHE_TTL_S, "")
            return ""

        trimmed = text[:max_chars].strip() if max_chars > 0 else text.strip()
        with self._ctx_lock:
            self._ctx_cache[cache_key] = (now, _CONTEXT_CACHE_TTL_S, trimmed)
        return trimmed

    @staticmethod
    def _redact(text: str, token: str) -> str:
        if token and token in (text or ""):
            return text.replace(token, "[REDACTED]")
        return text or ""
