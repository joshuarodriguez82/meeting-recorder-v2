"""
AI Context Hub sync: push structured meeting outcomes and pull project context.

Modeled on `services/portal_push_service.py` so nothing runs on the
`record -> finalize -> process` hot path:

  - Transport: stateless Streamable HTTP JSON-RPC (`POST {hubUrl}/mcp`,
    `method: "tools/call"`), using a Hub Personal Access Token
    (`Authorization: Bearer <token>`). The Hub's `/api/*` endpoints
    require Cognito JWTs; `/mcp` is the sanctioned PAT endpoint.
  - Content: pushes Meeting Recorder's structured extraction
    (`record_session` with `kind="meeting"`, `create_task` for open
    action items, `save_memory` for decisions). Structured summaries can
    include names and quoted points from the meeting; raw transcripts and
    audio files never leave the machine.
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
import hashlib
import itertools
import json
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import secrets
from utils.logger import get_logger

logger = get_logger(__name__)

BINDINGS_FILENAME = "context_hub_bindings.json"
# The one connection set in Settings: hub address, personal workspace and
# token, shared by every client. Each client's meetings go to the hub
# project named after that client. scope_key() only produces
# [A-Za-z0-9._-], so this key can never collide with a client scope.
CONNECTION_KEY = "@connection"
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
# One line of list_projects output, as the hub writes it:
#   - **P-37** Engagements (active)
#   - **P-8** SA Tools Portal (private notes) (active) | repos: ...
_PROJECT_LINE_RE = re.compile(
    r"^\s*-\s*\*\*(P-[1-9][0-9]*)\*\*\s+(.+?)\s+\((active|paused|archived)\)\s*(?:\|.*)?$"
)
_PRIVATE_NOTES_SUFFIX_RE = re.compile(r"\s*\(private notes\)\s*$", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")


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


_LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def resolve_scope_in(
    data: Dict[str, Any], client_key: str, project_key: str = ""
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """The binding a (client, project) pair pushes to, from an already-read
    bindings map.

    The Settings connection covers every meeting that has a client. A
    bindings file written by 2.90.0 can still hold per-client entries;
    they apply only until a connection is saved (saving one folds them
    in), as the exact project binding, else the client-level one.
    """
    conn = data.get(CONNECTION_KEY)
    if isinstance(conn, dict):
        if (client_key or "").strip():
            return CONNECTION_KEY, conn
        return None, None
    if (project_key or "").strip():
        exact = scope_key(client_key, project_key)
        if exact in data:
            return exact, data[exact]
    if (client_key or "").strip():
        client_only = scope_key(client_key, "")
        if client_only in data:
            return client_only, data[client_only]
    return None, None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP 3xx redirects so Authorization headers are never
    forwarded to a different host or downgraded to plaintext HTTP."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _open_url(req: urllib.request.Request, timeout: float):
    # URL scheme and host are allow-listed (https / loopback http) and
    # redirects are disabled so Authorization never leaves the target host.
    return _NO_REDIRECT_OPENER.open(  # noqa: S310  # nosec B310  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        req, timeout=timeout
    )


def _legacy_item_fingerprint(*parts: str) -> str:
    """Fingerprint written by builds before the push ledger (title, owner
    and due joined). Read only, to migrate an interrupted push."""
    raw = "\x1f".join((p or "").strip().lower() for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


_FP_SPACE_RE = re.compile(r"\s+")


def _item_fingerprint(text: str) -> str:
    """Identity of one pushed task or decision: its text, case, spacing and
    trailing punctuation ignored. Owner and due date are left out on
    purpose, so a re-processed meeting that only changes who owns an item
    or when it is due does not create a second hub task for it."""
    norm = _FP_SPACE_RE.sub(" ", (text or "").strip().lower()).rstrip(" .;:!,")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _payload_fingerprint(args: Dict[str, Any]) -> str:
    """What a session record says, ignoring the order of its list fields,
    so items that only moved around do not count as a change."""
    canon = {
        k: sorted(str(x) for x in v) if isinstance(v, list) else v
        for k, v in args.items()
    }
    raw = json.dumps(canon, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _base_url_error(url: str) -> Optional[str]:
    if not url:
        return "no URL"
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return "is not a valid URL"
    if parsed.scheme not in ("https", "http"):
        return "URL must be https:// (or http://localhost for local dev)"
    if not parsed.hostname:
        return "URL must include a hostname"
    if parsed.username is not None or parsed.password is not None:
        return "URL must not include credentials"
    if parsed.query or parsed.fragment:
        return "URL must not include query parameters or fragments"
    if parsed.scheme == "http" and parsed.hostname.lower() not in _LOCAL_HTTP_HOSTS:
        return "URL must be https:// (or http://localhost for local dev)"
    return None


def _norm_name(name: str) -> str:
    return _SPACE_RE.sub(" ", (name or "").strip()).casefold()


def _parse_projects(text: str) -> List[Tuple[str, str]]:
    """(project id, name) for each active project line of list_projects."""
    out: List[Tuple[str, str]] = []
    for line in (text or "").splitlines():
        m = _PROJECT_LINE_RE.match(line)
        if m and m.group(3) == "active":
            name = _PRIVATE_NOTES_SUFFIX_RE.sub("", m.group(2)).strip()
            out.append((m.group(1), name))
    return out


def _parse_workspaces(text: str, structured: Any) -> List[Dict[str, Any]]:
    """Workspace rows from list_workspaces: {"items": [{id, name, kind, role}]}."""
    payload: Any = structured if isinstance(structured, dict) else None
    if payload is None:
        try:
            payload = json.loads(text or "")
        except (json.JSONDecodeError, TypeError):
            return []
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []
    return [i for i in items if isinstance(i, dict) and i.get("id")]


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

    def __init__(
        self, recordings_dir: Path, get_hub_url=None, client_label=None
    ) -> None:
        self._dir = Path(recordings_dir)
        self._path = self._dir / BINDINGS_FILENAME
        self._lock = threading.Lock()
        self._get_hub_url = get_hub_url or (lambda: "")
        # client key -> the name the user gave the client, used to name
        # its hub project. Falls back to the session's own client string.
        self._client_label = client_label or (lambda key: "")
        self._ctx_cache: Dict[str, Tuple[float, float, str]] = {}
        self._ctx_lock = threading.Lock()
        self._session_locks: Dict[str, threading.Lock] = {}
        self._session_locks_guard = threading.Lock()
        self._rpc_ids = itertools.count(1)

    def _session_lock(self, key: str) -> threading.Lock:
        if not key:
            return threading.Lock()
        with self._session_locks_guard:
            lock = self._session_locks.get(key)
            if lock is None:
                if len(self._session_locks) >= 256:
                    for k in [
                        k for k, lk in list(self._session_locks.items())
                        if not lk.locked()
                    ]:
                        self._session_locks.pop(k, None)
                lock = threading.Lock()
                self._session_locks[key] = lock
            return lock

    # ── persistence ──────────────────────────────────────────────────

    def _quarantine_corrupt_file(self) -> Optional[Path]:
        """Move a corrupt bindings JSON file aside so bind/unbind can recover."""
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            self._path.replace(dest)
            return dest
        except OSError:
            return None

    def _read(
        self,
        *,
        raise_on_error: bool = False,
        recover_corrupt: bool = False,
    ) -> Dict[str, Any]:
        try:
            return json.loads(self._path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            return {}
        except json.JSONDecodeError as e:
            if recover_corrupt:
                moved = self._quarantine_corrupt_file()
                logger.warning(
                    f"context hub bindings corrupt ({e}); moved aside to "
                    f"{moved or 'discarded'} and starting fresh"
                )
                return {}
            if raise_on_error:
                raise
            logger.warning(
                f"context hub bindings unreadable ({e}); treating as none"
            )
            return {}
        except OSError as e:
            if raise_on_error:
                raise
            logger.warning(
                f"context hub bindings unreadable ({e}); treating as none"
            )
            return {}

    def _write(self, data: Dict[str, Any]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp: Optional[Path] = None
        try:
            fd = tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self._dir, delete=False, suffix=".tmp"
            )
            with fd as f:
                tmp = Path(f.name)
                json.dump(data, f, ensure_ascii=False, indent=2)
            tmp.replace(self._path)
        except Exception:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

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
        with self._lock:
            # Read (and quarantine if corrupt) BEFORE writing the keychain so
            # a read/permission error never leaves an orphaned keychain token.
            data = self._read(raise_on_error=True, recover_corrupt=True)
            if not secrets.set_secret(_TOKEN_KEY_FMT.format(scope=scope), token.strip()):
                raise RuntimeError(
                    "the OS keychain rejected the Context Hub token; binding was not created"
                )
            existing = data.get(scope) or {}
            same_target = (
                (existing.get("hubUrl") or "").strip().rstrip("/") == hub_url
                and (existing.get("workspaceId") or "").strip() == workspace_id.strip()
                and (existing.get("projectId") or "").strip() == project_id.strip()
            )
            existing_pushed = (
                list(existing.get("pushed_sessions") or []) if same_target else []
            )
            existing_steps = (
                dict(existing.get("pushed_steps") or {}) if same_target else {}
            )
            existing_items = (
                dict(existing.get("pushed_items") or {}) if same_target else {}
            )
            data[scope] = {
                "client": client_key.strip().lower(),
                "project": (project_key or "").strip().lower(),
                "hubUrl": hub_url,
                "workspaceId": workspace_id.strip(),
                "projectId": project_id.strip(),
                "workspaceName": (workspace_name or "").strip(),
                "projectName": (project_name or "").strip(),
                "workspaceKind": wk or ("unknown" if allow_shared else "personal"),
                "allowShared": bool(allow_shared),
                "boundAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "enabled": True,
                "broken": False,
                "broken_reason": "",
                "last_push_at": None,
                "last_push_result": None,
                "pushed_sessions": existing_pushed[-_MAX_PUSHED_HISTORY:],
                "pushed_steps": existing_steps,
                "pushed_items": existing_items,
            }
            self._write(data)
            entry = dict(data[scope])
        self.clear_context_cache()
        return entry

    def unbind(self, client_key: str, project_key: str = "") -> bool:
        scope = scope_key(client_key, project_key)
        with self._lock:
            data = self._read(raise_on_error=True, recover_corrupt=True)
            secrets.set_secret(_TOKEN_KEY_FMT.format(scope=scope), "")
            existed = scope in data
            data.pop(scope, None)
            self._write(data)
        self.clear_context_cache()
        return existed

    # ── the Settings connection ──────────────────────────────────────

    def connect(
        self, *, hub_url: str, token: str = "", workspace_id: str = ""
    ) -> Dict[str, Any]:
        """Save the one hub connection every client uses.

        The workspace must be personal: meeting outcomes carry names and
        quoted points, so a shared workspace is refused. Left blank, the
        workspace is the token owner's personal one. A blank token keeps
        the one already in the keychain for the same hub. Saving folds any
        per-client bindings from 2.90.0 into the connection: their push
        ledgers (so nothing is sent twice) and their hub projects (so each
        client keeps the project it was bound to).
        """
        hub_url = (hub_url or "").strip().rstrip("/")
        err = _base_url_error(hub_url)
        if err:
            raise ValueError(f"Hub address {err}")
        token = (token or "").strip()
        token_key = _TOKEN_KEY_FMT.format(scope=CONNECTION_KEY)
        if not token:
            with self._lock:
                existing = self._read().get(CONNECTION_KEY) or {}
            if (existing.get("hubUrl") or "").strip().rstrip("/") == hub_url:
                token = (secrets.get_secret(token_key) or "").strip()
        if not token:
            raise ValueError("Personal access token is required")

        ws_id, ws_name = self._find_personal_workspace(
            hub_url, token, (workspace_id or "").strip()
        )
        # Proves the token can read the workspace before anything is saved.
        self._list_projects(hub_url, token, ws_id)

        with self._lock:
            data = self._read(raise_on_error=True, recover_corrupt=True)
            if not secrets.set_secret(token_key, token):
                raise RuntimeError(
                    "the OS keychain rejected the Context Hub token; nothing was saved"
                )
            existing = data.get(CONNECTION_KEY) or {}
            same = (
                (existing.get("hubUrl") or "").strip().rstrip("/") == hub_url
                and (existing.get("workspaceId") or "").strip() == ws_id
            )
            pushed = list(existing.get("pushed_sessions") or []) if same else []
            items = dict(existing.get("pushed_items") or {}) if same else {}
            client_projects = (
                dict(existing.get("clientProjects") or {}) if same else {}
            )
            for key in [k for k in data if k != CONNECTION_KEY]:
                old = data.pop(key)
                secrets.set_secret(_TOKEN_KEY_FMT.format(scope=key), "")
                if not isinstance(old, dict):
                    continue
                if (
                    (old.get("hubUrl") or "").strip().rstrip("/") != hub_url
                    or (old.get("workspaceId") or "").strip() != ws_id
                ):
                    continue
                for sid in old.get("pushed_sessions") or []:
                    if sid not in pushed:
                        pushed.append(sid)
                for sid, entry in (old.get("pushed_items") or {}).items():
                    items.setdefault(sid, entry)
                client = (old.get("client") or "").strip()
                if client and not (old.get("project") or "").strip():
                    client_projects.setdefault(scope_key(client), {
                        "projectId": (old.get("projectId") or "").strip(),
                        "projectName": (old.get("projectName") or "").strip(),
                    })
            while len(items) > _MAX_PUSHED_HISTORY:
                items.pop(next(iter(items)))
            data[CONNECTION_KEY] = {
                "hubUrl": hub_url,
                "workspaceId": ws_id,
                "workspaceName": ws_name,
                "workspaceKind": "personal",
                "connectedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "enabled": True,
                "broken": False,
                "broken_reason": "",
                "last_push_at": existing.get("last_push_at") if same else None,
                "last_push_result": existing.get("last_push_result") if same else None,
                "pushed_sessions": pushed[-_MAX_PUSHED_HISTORY:],
                "pushed_items": items,
                "clientProjects": client_projects,
            }
            self._write(data)
        self.clear_context_cache()
        return self.connection_status()

    def disconnect(self) -> bool:
        with self._lock:
            data = self._read(raise_on_error=True, recover_corrupt=True)
            secrets.set_secret(_TOKEN_KEY_FMT.format(scope=CONNECTION_KEY), "")
            existed = CONNECTION_KEY in data
            data.pop(CONNECTION_KEY, None)
            self._write(data)
        self.clear_context_cache()
        return existed

    def connection_status(self) -> Dict[str, Any]:
        """The Settings card's view of the connection. Never holds the token."""
        with self._lock:
            data = self._read()
        conn = data.get(CONNECTION_KEY)
        legacy = sum(1 for k in data if k != CONNECTION_KEY)
        if not isinstance(conn, dict):
            return {"connected": False, "legacy_bindings": legacy}
        clients = [
            {
                "client": key,
                "project_id": (v or {}).get("projectId", ""),
                "project_name": (v or {}).get("projectName", ""),
            }
            for key, v in sorted((conn.get("clientProjects") or {}).items())
            if isinstance(v, dict)
        ]
        return {
            "connected": True,
            "hub_url": conn.get("hubUrl", ""),
            "workspace_id": conn.get("workspaceId", ""),
            "workspace_name": conn.get("workspaceName", ""),
            "token_present": bool(
                secrets.get_secret(_TOKEN_KEY_FMT.format(scope=CONNECTION_KEY))
            ),
            "enabled": bool(conn.get("enabled")),
            "broken": bool(conn.get("broken")),
            "broken_reason": conn.get("broken_reason", ""),
            "last_push_at": conn.get("last_push_at"),
            "last_push_result": conn.get("last_push_result"),
            "pushed_count": len(conn.get("pushed_sessions") or []),
            "clients": clients,
            "legacy_bindings": legacy,
        }

    def _find_personal_workspace(
        self, hub_url: str, token: str, wanted: str
    ) -> Tuple[str, str]:
        """(id, name) of the personal workspace to push to. Refuses a
        shared one and fails closed when the hub cannot say which it is."""
        try:
            text, structured = self._call_mcp_tool_raw(
                hub_url, token, "use_tool",
                {"name": "list_workspaces", "arguments": {}}, timeout_s=10.0,
            )
        except HubBindingBroken:
            raise ValueError("The hub rejected the personal access token")
        except (HubTransient, HubPermanent) as e:
            raise ValueError(f"Could not read your hub workspaces: {e}")
        rows = _parse_workspaces(text, structured)
        if wanted:
            hit = next((r for r in rows if str(r.get("id")) == wanted), None)
            if hit is None:
                raise ValueError(
                    f"Workspace {wanted} is not one of your hub workspaces"
                )
            kind = str(hit.get("kind") or "").strip().lower()
            if kind != "personal":
                raise ValueError(
                    f"Workspace {wanted} is {kind or 'not personal'}. Meeting outcomes "
                    "carry names and quoted points, so only your personal workspace "
                    "is accepted. Leave Workspace ID blank to use it."
                )
            return wanted, str(hit.get("name") or "")
        personal = [
            r for r in rows if str(r.get("kind") or "").strip().lower() == "personal"
        ]
        personal.sort(key=lambda r: 0 if r.get("role") == "owner" else 1)
        if not personal:
            raise ValueError("No personal workspace found for this access token")
        return str(personal[0]["id"]), str(personal[0].get("name") or "")

    def _list_projects(
        self, hub_url: str, token: str, workspace_id: str, *,
        timeout_s: float = _HTTP_TIMEOUT_S, scope: Optional[str] = None,
    ) -> List[Tuple[str, str]]:
        try:
            text = self._call_mcp_tool(
                hub_url, token, "use_tool",
                {"name": "list_projects", "arguments": {"workspace_id": workspace_id}},
                timeout_s=timeout_s, scope=scope,
            )
        except HubBindingBroken:
            if scope:
                raise
            raise ValueError("The hub rejected the personal access token")
        except (HubTransient, HubPermanent) as e:
            if scope:
                raise
            raise ValueError(f"Could not list the workspace's projects: {e}")
        return _parse_projects(text)

    def _remember_client_project(
        self, client: str, project_id: str, project_name: str
    ) -> None:
        with self._lock:
            data = self._read()
            conn = data.get(CONNECTION_KEY)
            if not isinstance(conn, dict):
                return
            cp = dict(conn.get("clientProjects") or {})
            cp[scope_key(client)] = {
                "projectId": project_id, "projectName": project_name,
            }
            conn["clientProjects"] = cp
            self._write(data)

    def _forget_client_project(self, client: str) -> None:
        with self._lock:
            data = self._read()
            conn = data.get(CONNECTION_KEY)
            if not isinstance(conn, dict):
                return
            cp = dict(conn.get("clientProjects") or {})
            if cp.pop(scope_key(client), None) is not None:
                conn["clientProjects"] = cp
                self._write(data)

    def _client_name(self, client: str, session_client: str = "") -> str:
        try:
            label = (self._client_label(client) or "").strip()
        except Exception:
            label = ""
        return (label or (session_client or "").strip() or client)[:120]

    def _project_for_client(
        self,
        conn: Dict[str, Any],
        hub_url: str,
        token: str,
        client: str,
        *,
        session_client: str = "",
        create: bool = True,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> str:
        """The hub project a client's meetings go to: the one it used last,
        else the workspace's active project with the client's name, else
        (when create) a new project with that name."""
        cached = (conn.get("clientProjects") or {}).get(scope_key(client))
        if isinstance(cached, dict) and (cached.get("projectId") or "").strip():
            return cached["projectId"].strip()
        ws_id = (conn.get("workspaceId") or "").strip()
        name = self._client_name(client, session_client)
        scope = CONNECTION_KEY if create else None
        with self._session_lock(f"client:{scope_key(client)}"):
            # Another push may have resolved it while this one waited.
            with self._lock:
                fresh = (self._read().get(CONNECTION_KEY) or {})
            cached = (fresh.get("clientProjects") or {}).get(scope_key(client))
            if isinstance(cached, dict) and (cached.get("projectId") or "").strip():
                return cached["projectId"].strip()
            want = _norm_name(name)
            for pid, pname in self._list_projects(
                hub_url, token, ws_id, timeout_s=timeout_s, scope=scope
            ):
                if _norm_name(pname) == want:
                    self._remember_client_project(client, pid, pname)
                    return pid
            if not create:
                return ""
            reply = self._call_mcp_tool(
                hub_url, token, "use_tool",
                {"name": "upsert_project", "arguments": {
                    "workspace_id": ws_id,
                    "name": name,
                    "description": (
                        f"Meetings recorded for {name} with Meeting Recorder: "
                        "summaries, open action items and decisions."
                    ),
                }},
                scope=CONNECTION_KEY,
            )
            for pid, pname in self._list_projects(
                hub_url, token, ws_id, scope=CONNECTION_KEY
            ):
                if _norm_name(pname) == want:
                    self._remember_client_project(client, pid, pname)
                    return pid
            m = re.search(r"\bP-[1-9][0-9]*\b", reply or "")
            if not m:
                raise HubPermanent(
                    f"Context Hub created no project named {name!r}"
                )
            self._remember_client_project(client, m.group(0), name)
            return m.group(0)

    def _resolve_scope(
        self, client_key: str, project_key: str = ""
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """Look up exact (client, project) binding, falling back to client-level."""
        with self._lock:
            data = self._read()
        return resolve_scope_in(data, client_key, project_key)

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
                # The per-item ledger can hold hundreds of sessions; the
                # settings screen needs only how many meetings went up.
                entry["pushed_count"] = len(entry.get("pushed_sessions") or [])
                for k in ("pushed_items", "pushed_steps"):
                    entry.pop(k, None)
            out[scope] = entry
        return out

    def should_push(self, client_key: str, project_key: str = "") -> bool:
        # A meeting with no client has no hub project to go to.
        if not (client_key or "").strip():
            return False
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
                    # The legacy in-flight record is folded into
                    # pushed_items by the push itself.
                    steps = dict(b.get("pushed_steps") or {})
                    steps.pop(session_id, None)
                    b["pushed_steps"] = steps
            self._write(data)

    def _save_step_progress(
        self, scope: str, session_id: str, progress: Dict[str, Any]
    ) -> None:
        """Persist what has been sent for one session after every call, and
        keep it after the push completes. A retry after a 503 mid-push, a
        forced re-sync and a re-processed meeting all read this ledger, so
        none of them creates a second hub record for something already sent.
        """
        if not session_id:
            return
        with self._lock:
            data = self._read()
            b = data.get(scope)
            if not b:
                return
            items = dict(b.get("pushed_items") or {})
            items.pop(session_id, None)  # re-insert: newest last
            items[session_id] = {
                "session": str(progress.get("session") or ""),
                "tasks": [str(x) for x in progress.get("tasks") or []],
                "memories": [str(x) for x in progress.get("memories") or []],
            }
            while len(items) > _MAX_PUSHED_HISTORY:
                items.pop(next(iter(items)))
            b["pushed_items"] = items
            self._write(data)

    @staticmethod
    def _ledger_for(
        binding: Dict[str, Any],
        sid: str,
        *,
        session_fp: str,
        open_items: List[Any],
        decisions: List[Any],
    ) -> Dict[str, Any]:
        """What the hub already holds for this session.

        Read from ``pushed_items``. A session pushed by an earlier build
        has no entry there: when it is listed in ``pushed_sessions`` every
        current item is taken as already sent (the earlier build sent them
        all and kept no per-item record), and an interrupted push's
        ``pushed_steps`` entry is mapped onto the current items.
        """
        entry = (binding.get("pushed_items") or {}).get(sid) if sid else None
        if isinstance(entry, dict):
            return {
                "session": str(entry.get("session") or ""),
                "tasks": [str(x) for x in entry.get("tasks") or []],
                "memories": [str(x) for x in entry.get("memories") or []],
            }

        task_fps = [_item_fingerprint(getattr(i, "text", "")) for i in open_items]
        mem_fps = [
            _item_fingerprint(
                (getattr(d, "title", "") or "").strip()
                or (getattr(d, "decided", "") or "")
            )
            for d in decisions
        ]
        if sid and sid in (binding.get("pushed_sessions") or []):
            return {"session": session_fp, "tasks": task_fps, "memories": mem_fps}

        steps = (binding.get("pushed_steps") or {}).get(sid) if sid else None
        if not isinstance(steps, dict):
            return {"session": "", "tasks": [], "memories": []}

        def _mapped(done: List[Any], fps: List[str], legacy: List[str]) -> List[str]:
            out: List[str] = []
            for mark in done or []:
                if isinstance(mark, int) and 0 <= mark < len(fps):
                    out.append(fps[mark])
                elif isinstance(mark, str) and mark in legacy:
                    out.append(fps[legacy.index(mark)])
            return out

        legacy_tasks = [
            _legacy_item_fingerprint(
                (getattr(i, "text", "") or "").strip(),
                (getattr(i, "owner", "") or "").strip(),
                (getattr(i, "due", None) or "").strip(),
            )
            for i in open_items
        ]
        legacy_mems = [
            _legacy_item_fingerprint(
                (getattr(d, "title", "") or "").strip(),
                (getattr(d, "decided", "") or "").strip(),
            )
            for d in decisions
        ]
        return {
            "session": session_fp if steps.get("session") else "",
            "tasks": _mapped(steps.get("tasks"), task_fps, legacy_tasks),
            "memories": _mapped(steps.get("memories"), mem_fps, legacy_mems),
        }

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
            with _open_url(req, timeout=timeout_s) as resp:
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

        detail = self._redact(text.strip(), token)[:300]
        if status in (401, 403):
            if scope:
                self._record_result(
                    scope,
                    ok=False,
                    broken=True,
                    note=f"{status} — Context Hub token rejected; re-bind in Settings. {detail}",
                )
            raise HubBindingBroken(f"Context Hub token rejected ({status})")
        if 300 <= status < 400:
            if scope:
                self._record_result(
                    scope,
                    ok=False,
                    note=f"{status} — redirect refused (check Hub URL)",
                )
            raise HubPermanent(
                f"Context Hub returned redirect ({status}); refusing to forward credentials"
            )
        if status in (408, 429) or status >= 500:
            if scope:
                self._record_result(
                    scope, ok=False, note=f"{status} — transient; will retry"
                )
            raise HubTransient(f"Context Hub returned {status}: {detail}")
        if status < 200 or status >= 300:
            if scope:
                self._record_result(scope, ok=False, note=f"{status} — {detail}")
            raise HubPermanent(f"Context Hub rejected {tool_name} ({status}): {detail}")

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
            safe = self._redact(reply_text, token)[:300]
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
        sid = (getattr(session, "session_id", "") or "").strip()
        with self._session_lock(sid):
            return self._push_session_locked(session, sid=sid, force=force)

    def _push_session_locked(
        self, session: Any, *, sid: str, force: bool
    ) -> Dict[str, Any]:
        client = (getattr(session, "client", "") or "").strip().lower()
        project = (getattr(session, "project", "") or "").strip().lower()

        scope, binding = self._resolve_scope(client, project)
        if not scope or not binding or not binding.get("enabled"):
            raise HubPermanent("no enabled Context Hub binding for this scope")
        if binding.get("broken"):
            raise HubBindingBroken(
                binding.get("broken_reason") or "binding marked broken"
            )

        ws_id = (binding.get("workspaceId") or "").strip()
        is_conn = scope == CONNECTION_KEY
        hub_url = ""
        token = ""  # noqa: S105  # nosec B105 - filled from the keychain below

        def _credentials() -> Tuple[str, str]:
            url = (binding.get("hubUrl") or self._get_hub_url() or "").strip().rstrip("/")
            err = _base_url_error(url)
            if err:
                raise HubPermanent(f"Context Hub URL {err}")
            tok = secrets.get_secret(_TOKEN_KEY_FMT.format(scope=scope)) or ""
            if not tok:
                raise HubPermanent(
                    "no Context Hub token on this device: enter it in Settings, Context Hub"
                )
            return url, tok

        if is_conn:
            # Every client shares the connection; the client picks the
            # hub project (named after it, created on first push).
            cached = (binding.get("clientProjects") or {}).get(scope_key(client))
            proj_id = (
                (cached.get("projectId") or "").strip()
                if isinstance(cached, dict) else ""
            )
            if not proj_id:
                hub_url, token = _credentials()
                proj_id = self._project_for_client(
                    binding, hub_url, token, client,
                    session_client=getattr(session, "client", "") or "",
                )
        else:
            proj_id = (binding.get("projectId") or "").strip()
        if not ws_id or not proj_id:
            raise HubPermanent("Context Hub binding is missing workspaceId or projectId")
        # The hub project is the client, so the recorder project it was
        # filed under travels with the record.
        recorder_project = (
            (getattr(session, "project", "") or "").strip() if is_conn else ""
        )

        open_items = [
            item for item in (getattr(session, "action_items_struct", None) or [])
            if (getattr(item, "status", "open") or "open").lower() == "open"
            and (getattr(item, "text", "") or "").strip()
        ][:_MAX_TASKS_PER_SESSION]
        valid_decs = [
            dec for dec in (getattr(session, "decisions_struct", None) or [])
            if (getattr(dec, "title", "") or "").strip()
            or (getattr(dec, "decided", "") or "").strip()
        ][:_MAX_MEMORIES_PER_SESSION]

        session_args = _build_session_payload(session, ws_id, proj_id)
        if recorder_project:
            session_args["goal"] = (
                f"Meeting ({recorder_project}): "
                + session_args["goal"].removeprefix("Meeting: ")
            )[:500]
        session_fp = _payload_fingerprint(session_args)
        progress = self._ledger_for(
            binding, sid,
            session_fp=session_fp, open_items=open_items, decisions=valid_decs,
        )

        # The session record goes once. A forced sync sends it again only
        # when what it would say has changed (the meeting was re-processed);
        # an automatic push never re-records a meeting the hub already has.
        send_session = not progress["session"] or (
            force and progress["session"] != session_fp
        )
        new_tasks = []
        seen = set(progress["tasks"])
        for item in open_items:
            fp = _item_fingerprint(getattr(item, "text", ""))
            if fp not in seen:
                seen.add(fp)
                new_tasks.append((fp, item))
        new_decs = []
        seen = set(progress["memories"])
        for dec in valid_decs:
            fp = _item_fingerprint(
                (getattr(dec, "title", "") or "").strip()
                or (getattr(dec, "decided", "") or "")
            )
            if fp not in seen:
                seen.add(fp)
                new_decs.append((fp, dec))

        if not (send_session or new_tasks or new_decs):
            # Nothing the hub lacks. Record the migrated ledger so the next
            # push does not have to work it out again.
            self._save_step_progress(scope, sid, progress)
            return {
                "skipped": True,
                "reason": "already_pushed",
                "session_id": sid,
                "session_pushed": False,
                "tasks_created": 0,
                "memories_created": 0,
            }

        if not token:
            hub_url, token = _credentials()

        session_pushed = False
        if send_session:
            try:
                self._call_mcp_tool(
                    hub_url, token, "record_session", session_args, scope=scope
                )
            except HubPermanent:
                # The client's project may have been deleted or archived
                # on the hub: look it up afresh on the retry.
                if is_conn:
                    self._forget_client_project(client)
                raise
            progress["session"] = session_fp
            session_pushed = True
            self._save_step_progress(scope, sid, progress)

        tasks_created = 0
        for fp, item in new_tasks:
            title = (getattr(item, "text", "") or "").strip()
            owner = (getattr(item, "owner", "") or "").strip()
            due = (getattr(item, "due", None) or "").strip()
            task_args: Dict[str, Any] = {
                "workspace_id": ws_id,
                "project_id": proj_id,
                "title": title[:200],
                "status": "up_next",
                "tags": ["meeting-action"],
            }
            desc_parts = []
            if recorder_project:
                desc_parts.append(f"Project: {recorder_project}")
            if owner:
                desc_parts.append(f"Owner: {owner}")
            if sid:
                desc_parts.append(f"Source session: {sid}")
            if desc_parts:
                task_args["description"] = "\n".join(desc_parts)
            if due and _ISO_DATE_RE.match(due):
                task_args["due_date"] = due
            self._call_mcp_tool(hub_url, token, "create_task", task_args, scope=scope)
            progress["tasks"].append(fp)
            tasks_created += 1
            self._save_step_progress(scope, sid, progress)

        memories_created = 0
        for fp, dec in new_decs:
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
            progress["memories"].append(fp)
            memories_created += 1
            self._save_step_progress(scope, sid, progress)

        note = (
            f"ok: session={sid} tasks={tasks_created} memories={memories_created}"
        )
        self._record_result(scope, ok=True, note=note, session_id=sid or None)
        with self._ctx_lock:
            self._ctx_cache.pop(scope, None)
            self._ctx_cache.pop(f"{scope}:{scope_key(client)}", None)
        logger.info(f"context hub push {scope}: {note}")
        return {
            "skipped": False,
            "session_id": sid,
            "session_pushed": session_pushed,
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

        cache_key = (
            f"{scope}:{scope_key(client_key)}" if scope == CONNECTION_KEY else scope
        )
        now = time.monotonic()
        with self._ctx_lock:
            cached = self._ctx_cache.get(cache_key)
            if cached and (now - cached[0]) < cached[1]:
                raw_cached = cached[2]
                return raw_cached[:max_chars].strip() if max_chars > 0 else raw_cached

        ws_id = (binding.get("workspaceId") or "").strip()
        if scope == CONNECTION_KEY:
            # Never creates a project: a client with none yet has no
            # context to read.
            try:
                proj_id = self._project_for_client(
                    binding, hub_url, token, (client_key or "").strip().lower(),
                    create=False, timeout_s=_PULL_TIMEOUT_S,
                )
            except Exception as e:
                logger.debug(f"Context Hub project lookup failed: {e}")
                proj_id = ""
            if not proj_id:
                with self._ctx_lock:
                    self._ctx_cache[cache_key] = (now, _PULL_FAILURE_CACHE_TTL_S, "")
                return ""
        else:
            proj_id = (binding.get("projectId") or "").strip()
        if not ws_id or not proj_id:
            return ""
        args: Dict[str, Any] = {
            "workspace_id": ws_id,
            "project_id": proj_id,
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

        cleaned = text.strip()
        with self._ctx_lock:
            self._ctx_cache[cache_key] = (now, _CONTEXT_CACHE_TTL_S, cleaned)
        return cleaned[:max_chars].strip() if max_chars > 0 else cleaned

    @staticmethod
    def _redact(text: str, token: str) -> str:
        if token and token in (text or ""):
            return text.replace(token, "[REDACTED]")
        return text or ""
