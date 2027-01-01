"""
AI Context Hub sync: push structured meeting outcomes and pull project context.

Nothing here runs on the `record -> finalize -> process` hot path:

  - Transport: stateless Streamable HTTP JSON-RPC (`POST {hubUrl}/mcp`,
    `method: "tools/call"`), using a Hub Personal Access Token
    (`Authorization: Bearer <token>`). The Hub's `/api/*` endpoints
    require Cognito JWTs; `/mcp` is the sanctioned PAT endpoint.
  - Content: pushes Meeting Recorder's structured extraction
    (`record_session` with `kind="meeting"`, decisions included, and
    `create_task` for open action items). Structured summaries can include
    names and quoted points from the meeting; raw transcripts and audio
    files never leave the machine. No memories are saved: nobody has
    chosen a meeting's decisions to be current facts for every AI tool,
    and a later meeting does not replace them.
  - Once: each record and task goes with an id made from the session id
    (`external_id`). Sent again with the same one, the hub answers with
    what it has and writes nothing. What was sent is noted here as well
    (`hub_ledger.py`), which saves the calls and tells what to correct.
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
import socket
import textwrap
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from config import secrets
from core.channel_attribution import OWNER_SPEAKER_DISPLAY_NAME
from core.speaker_roster import _name_tokens, is_unnamed, meeting_people
from services.hub_ledger import HubLedger, Sent, as_sent, nothing_sent
from utils.atomic_io import write_text_atomic
from utils.endpoint_guard import open_without_redirect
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
_MAX_TASKS_PER_SESSION = 20
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WS_KIND_HEAD_RE = re.compile(r"^Workspace\b[^|\n]*\|\s*([a-zA-Z0-9_-]+)\s*\|", re.IGNORECASE)
# One line of list_projects output, as the hub writes it:
#   - **P-37** Engagements (active)
#   - **P-8** Acme Rollout (private notes) (active) | repos: ...
_PROJECT_LINE_RE = re.compile(
    r"^\s*-\s*\*\*(P-[1-9][0-9]*)\*\*\s+(.+?)\s+\(([a-z][a-z _-]*)\)\s*(?:\|.*)?$"
)
_PRIVATE_NOTES_SUFFIX_RE = re.compile(r"\s*\(private notes\)\s*$", re.IGNORECASE)
# list_projects named only the newest ones, without saying that there are
# more (seen 2026-12-26). A list this long is not taken for all of them.
_PROJECTS_LISTED = 25
# get_context, asked for a project by name, opens the one with that name:
# "# Acme (My workspace/P-12)", or lists those that come close:
# "- My workspace/P-12 Acme (workspace aaaaaaaaa2)".
_CONTEXT_WS_RE = re.compile(r"^Workspace: (.*) \(`([a-z2-7]{10})`\)", re.M)
_CONTEXT_STATUS_RE = re.compile(r"\| Status: ([a-z][a-z _-]*?)\s*(?:\||$)", re.M)
_CONTEXT_CHOICE_RE = re.compile(
    r"^- (?:.*?/)?(P-[1-9][0-9]*) (.+) \(workspace ([a-z2-7]{10})\)\s*$", re.M)
_CONTEXT_NONE_RE = re.compile(r"^# (?:No project found|Several projects match)\b", re.M)
_SPACE_RE = re.compile(r"\s+")


class HubTransient(Exception):
    """Retryable: 429, 5xx, timeout, or network failure."""

    # True when the hub certainly did not take the call. Otherwise it may
    # have done what was asked and only the answer is missing.
    unsent = False


def _unsent(message: str) -> HubTransient:
    error = HubTransient(message)
    error.unsent = True
    return error


class HubPermanent(Exception):
    """Not retryable: invalid payload, missing binding, or MCP tool error."""


class HubBindingBroken(Exception):
    """401 / 403: token rejected or revoked. Binding is marked broken."""


def scope_key(client_key: str, project_key: str = "") -> str:
    """Stable key for one client and, if given, project."""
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


def _open_url(req: urllib.request.Request, timeout: float):
    # URL scheme and host are allow-listed (https / loopback http), and a
    # redirect is refused so Authorization never leaves the target host.
    return open_without_redirect(req, timeout)


def _legacy_item_fingerprint(*parts: str) -> str:
    """Fingerprint written by builds before the push ledger (title, owner
    and due joined). Read only, to migrate an interrupted push."""
    raw = "\x1f".join((p or "").strip().lower() for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


_FP_SPACE_RE = re.compile(r"\s+")


def _item_fingerprint(text: str) -> str:
    """Identity of one pushed task: its text, case, spacing and
    trailing punctuation ignored. Owner and due date are left out on
    purpose, so a re-processed meeting that only changes who owns an item
    or when it is due does not create a second hub task for it."""
    norm = _FP_SPACE_RE.sub(" ", (text or "").strip().lower()).rstrip(" .;:!,")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _read_reply(resp: Any, rpc_id: int, timeout_s: float) -> str:
    """The JSON of a hub reply.

    MCP lets a server answer as an event stream, ``data:`` lines with the
    reply in them, and the hub is told that this is fine. Read only up to
    the reply: the stream may stay open after it. ``timeout_s`` is for the
    whole of it. The connection's own limit starts again with every line,
    and a server can send empty ones for ever to keep it open."""
    until = time.monotonic() + timeout_s
    headers = getattr(resp, "headers", None)
    kind = (headers.get("Content-Type") or "") if headers else ""
    if "text/event-stream" not in kind.lower():
        return resp.read().decode("utf-8", "replace")
    last = ""
    data: List[str] = []
    for raw in itertools.chain(resp, [b""]):
        if time.monotonic() > until:
            raise TimeoutError("the hub did not finish its reply in time")
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            last, data = "\n".join(data), []
            try:
                message = json.loads(last)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == rpc_id:
                break
    return last


def _content_mark(goal: Any, *lists: Any) -> str:
    """Tells whether a record on the hub is the one we wrote."""
    texts = [str(goal or "").strip(),
             *([str(t).strip() for t in entries or []] for entries in lists)]
    raw = json.dumps(texts, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _mark_of(record: Dict[str, Any]) -> str:
    return _content_mark(
        record.get("goal"), record.get("done"), record.get("nextSteps"),
        record.get("decisions"), record.get("openQuestions"))


def _args_mark(args: Dict[str, Any]) -> str:
    return _content_mark(
        args["goal"], args["done"], args["next_steps"],
        args.get("decisions"), args.get("open_questions"))


def _payload_fingerprint(args: Dict[str, Any]) -> str:
    """What a session record says, ignoring the order of its list fields,
    so items that only moved around do not count as a change."""
    canon = {
        k: sorted(str(x) for x in v) if isinstance(v, list) else v
        for k, v in args.items()
    }
    raw = json.dumps(canon, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# Most records or tasks the hub lists at once, and how many such lists are
# read at most. Without a cursor, a list is at its end.
_LISTED = 100
_MAX_LISTS = 50
# The last line of a list of tasks that goes on.
_MORE_RE = re.compile(r"^More results: pass cursor (\S+?)\.?\s*$", re.M)
# The statuses a task can have.
_TASK_STATUSES = ("backlog", "up_next", "in_progress", "blocked", "done")
_TASK_LINE_RE = re.compile(r"^- \[[a-z_]+\] \*\*(T-\d+)\*\* (.+?)\s*$", re.M)
_NO_TASKS = "No matching tasks."
_TASK_TAG = "meeting-action"
# What update_session can change of a record.
_CORRECTABLE = frozenset((
    "goal", "started_at", "ended_at", "done", "decisions", "open_questions",
    "next_steps", "links", "attendees"))
_RECORDS_CACHE_TTL_S = 60.0
_EARLIER_TTL_S = 600.0


def _squeezed(text: str) -> str:
    return _SPACE_RE.sub(" ", text or "").strip()


def _task_text(reply: str) -> str:
    """What a get_task answer says of the task. It comes as JSON, where
    quotes and line breaks are escaped, or as text."""
    try:
        task = json.loads(reply)
        return f"{task['title']}\n{task.get('description') or ''}"
    except (ValueError, TypeError, KeyError):
        return reply


def _parse_records(
    text: str, structured: Any
) -> Optional[Tuple[List[Dict[str, Any]], str]]:
    """The rows of a list_sessions reply, and the cursor for the next ones
    ("" at the end). None when it is not such a reply."""
    if not isinstance(structured, dict):
        try:
            structured = json.loads(text)
        except ValueError:
            structured = None
    rows = structured.get("items") if isinstance(structured, dict) else None
    if not isinstance(rows, list):
        return None
    return ([r for r in rows if isinstance(r, dict) and r.get("id")],
            str(structured.get("nextCursor") or ""))


def clean_hub_url(url: str) -> str:
    """The hub's address as it is kept: no slash at the end, and without
    the ``/mcp`` that the hub shows for AI tools, which is added to every
    request here."""
    return (url or "").strip().rstrip("/").removesuffix("/mcp").rstrip("/")


def _base_url_error(url: str) -> Optional[str]:
    if not url:
        return "no URL"
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        return "must not contain spaces or line breaks"
    try:
        parsed = urllib.parse.urlsplit(url)
        parsed.port  # noqa: B018 - raises when it is not a port number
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


def _project_number(project_id: str) -> int:
    return int(project_id.rpartition("-")[2])


def _parse_named(text: str, structured: Any, workspace_id: str,
                 name: str) -> Optional[List[str]]:
    """The ids of the workspace's projects called exactly ``name``, from
    get_context's answer to it. None when the answer is not understood."""
    if not isinstance(structured, dict):
        try:
            structured = json.loads(text)
        except (ValueError, RecursionError):
            structured = None
    if isinstance(structured, dict) and structured.get("markdown"):
        text = str(structured["markdown"])
    # What follows is what people wrote.
    top = (text or "").split("\n## ", 1)[0]
    want = _norm_name(name)

    def is_it(found: str) -> bool:
        return _norm_name(_PRIVATE_NOTES_SUFFIX_RE.sub("", found)) == want
    if _CONTEXT_NONE_RE.search(top):
        return [pid for pid, found, ws in _CONTEXT_CHOICE_RE.findall(top)
                if ws == workspace_id and is_it(found)]
    where = _CONTEXT_WS_RE.search(top)
    head = where and re.search(
        rf"^# (.+) \({re.escape(where.group(1))}/(P-[1-9][0-9]*)\)\s*$",
        top, re.M)
    if not head:
        return None
    return [head.group(2)] if (
        where.group(2) == workspace_id and is_it(head.group(1))) else []


def _parse_projects(text: str) -> List[Tuple[str, str]]:
    """(project id, name) for each project line of list_projects: active
    ones first, then paused, then archived, then any other status."""
    order = ("active", "paused", "archived")
    found: List[Tuple[int, str, str]] = []
    for line in (text or "").splitlines():
        m = _PROJECT_LINE_RE.match(line)
        if m:
            name = _PRIVATE_NOTES_SUFFIX_RE.sub("", m.group(2)).strip()
            found.append((
                order.index(m.group(3)) if m.group(3) in order else len(order),
                m.group(1), name))
    found.sort(key=lambda row: row[0])
    return [(pid, name) for _, pid, name in found]


def _client_project(
    conn: Dict[str, Any], client: str, name: str = ""
) -> Optional[Dict[str, Any]]:
    """The hub project the connection remembers for a client.

    Kept by the client's name. 2.91 kept it by scope_key(), which is the
    same for "Acme Corp", "Acme & Corp" and "Acme/Corp" and for any two
    names without a Latin letter, so one client's meetings went to the
    other's project. An entry of that kind counts unless it is named after
    such another client."""
    kept = conn.get("clientProjects")
    if not isinstance(kept, dict):
        return None
    entry = kept.get(_norm_name(client))
    if not isinstance(entry, dict):
        entry = kept.get(scope_key(client))
        if not isinstance(entry, dict):
            return None
        theirs = str(entry.get("projectName") or "")
        names = {_norm_name(client), _norm_name(name)}
        if (_norm_name(theirs) not in names
                and scope_key(theirs) == scope_key(client)):
            return None
    return entry if str(entry.get("projectId") or "").strip() else None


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

    hub_url = clean_hub_url(str(blob.get("hubUrl") or blob.get("hub_url") or ""))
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
        # Sessions keep local time without a zone, which astimezone() takes
        # as this computer's.
        dt = dt.astimezone(datetime.timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return None


_LIST_MARK_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_BOLD_RE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_ITALIC_RE = re.compile(r"(?<![*\w])\*(?=[^\s*])([^*]+?)(?<=\S)\*(?![*\w])")
_ONLY_EMPHASIS_RE = re.compile(r"^(\*{1,3}|__)(?=\S)[^*]+?(?<=\S)\1$")
_HEADING_RE = re.compile(r"#{1,6}(\s|$)")
_TABLE_RULE_RE = re.compile(r"^[\s|:\-]*-[\s|:\-]*$")

# What the hub takes: entries in "done", and characters in each.
_MAX_DONE = 30
_MAX_ENTRY = 500
# The hub takes this many bytes of record in all, however many entries.
_MAX_RECORD_BYTES = 8192
# What it stores beside what is sent, and counts too.
_RECORD_DEFAULTS: Dict[str, Any] = {
    "decisions": [], "files": [], "commits": [], "open_questions": [],
    "artifacts": [], "visibility": "members"}
# Shortening a record stops here before it takes from everything alike.
_MIN_DONE = 10
_REST = "The rest of the summary is in Meeting Recorder"
# A task title that still reads on a board.
_MAX_TITLE = 80
# So much of a shortened action is enough to know it by.
_TELLING = 60
# Less of a reason than this says nothing.
_MIN_REASON = 30
# "Recorded session **S-17** for project ..."
_RECORD_ID_RE = re.compile(r"\*\*(S-\d+)\*\*")
# "Session **S-17** of project ... was already there.", and "Nothing was
# written: task **T-9** was already there with this external_id".
_WAS_THERE_RE = re.compile(
    r"^(?:Session|Nothing was written: task) \*\*[ST]-\d+\*\*"
    r".*\bwas already there\b")


def _record_id(sid: str) -> str:
    """What the hub knows a meeting by, so that it takes each once."""
    return f"meeting-recorder:{sid}"


def _task_id(sid: str, fingerprint: str) -> str:
    """The same for one of its tasks. The letter is for the hub's check for
    card numbers: a fingerprint can be sixteen digits."""
    return f"{_record_id(sid)}:t{fingerprint}"


def _knows_no_ids(error: Exception) -> bool:
    """Whether a hub from before 2026-12-30 refused the id as a field it
    does not have, and not for what it says."""
    why = str(error)
    return "external_id" in why and "nrecognized" in why


def _is_listed(texts: Iterable[str], owners: Iterable[str],
               steps: Iterable[Any]) -> bool:
    """Whether a record lists an action, as "<text>" or "<owner>: <text>",
    shortened where the record was too long."""
    def plain(words: str) -> str:
        return _squeezed(words).lower().rstrip(" .;:!,")
    ways = {plain(f"{owner}: {text}" if owner else text)
            for text in texts for owner in ("", *owners)}
    for step in map(str, steps):
        line = plain(step.rstrip("…"))
        # The start of a text tells it from others only when it is long.
        if line in ways or (
                (step.endswith("…") or len(step) >= _MAX_ENTRY)
                and len(line) >= _TELLING and any(
                    way.startswith(line) for way in ways)):
            return True
    return False


def _task_marks(text: str, record: str) -> List[str]:
    """What tells a task from others on the hub: its title, the line that
    names its meeting, and the whole text where the title is cut."""
    title = _short_title(text, _MAX_TITLE)
    return [title, f"Meeting: {record}" if record else "",
            text if title != text else ""]


def _same_people_and_links(record: Dict[str, Any], args: Dict[str, Any]) -> bool:
    def of(source: Dict[str, Any]) -> Tuple[Set[str], Set[str]]:
        rows = [[r for r in source.get(key) or [] if isinstance(r, dict)]
                for key in ("attendees", "links")]
        return ({str(r.get("name")) for r in rows[0]},
                {str(r.get("id")) for r in rows[1]})
    return of(record) == of(args)


def _plain_lines(markdown: Optional[str]) -> List[str]:
    """The lines of an AI answer as plain text: the hub shows every
    character it gets."""
    lines: List[str] = []
    for raw in str(markdown or "").splitlines():
        line = _LIST_MARK_RE.sub("", raw).strip()
        if not line or _HEADING_RE.match(line) or _TABLE_RULE_RE.match(line):
            continue
        if line.startswith("|"):
            line = " | ".join(c.strip() for c in line.strip("|").split("|"))
        heading = bool(_ONLY_EMPHASIS_RE.match(line))
        line = _ITALIC_RE.sub(r"\1", _BOLD_RE.sub(r"\2", line)).strip()
        if heading and line[-1:] not in ".:;!?":
            line += ":"
        lines += textwrap.wrap(line, _MAX_ENTRY, break_on_hyphens=False)
    return lines


def _joined(a: str, b: str) -> str:
    return a + (" " if a[-1:] in ".:;!?" else ". ") + b


def _summary_lines(markdown: Optional[str]) -> List[str]:
    """A summary in the entries the hub takes. A longer one has its
    shortest neighbours joined, so that all of it arrives. Where that
    leaves gaps, each entry is filled up before the next."""
    plain = _plain_lines(markdown)
    lines, counts = list(plain), [1] * len(plain)
    while len(lines) > _MAX_DONE:
        joins = [(len(a) + len(b), i)
                 for i, (a, b) in enumerate(zip(lines, lines[1:]))
                 if len(a) + len(b) + 2 <= _MAX_ENTRY
                 # A heading stays with what follows it.
                 and not b.endswith(":")]
        if not joins:
            break
        i = min(joins)[1]
        lines[i:i + 2] = [_joined(lines[i], lines[i + 1])]
        counts[i:i + 2] = [counts[i] + counts[i + 1]]
    if len(lines) > _MAX_DONE:
        full, held = plain[:1], [1]
        for line in plain[1:]:
            if len(full[-1]) + len(line) + 2 <= _MAX_ENTRY:
                full[-1] = _joined(full[-1], line)
                held[-1] += 1
            else:
                full.append(line)
                held.append(1)
        if sum(held[_MAX_DONE - 1:]) < sum(counts[_MAX_DONE - 1:]) or (
                len(full) <= _MAX_DONE):
            lines, counts = full, held
    if len(lines) > _MAX_DONE:
        left = sum(counts[_MAX_DONE - 1:])
        lines[_MAX_DONE - 1:] = [f"{left} more lines are in Meeting Recorder"]
    return lines


# Only the app's own form. "Speaker 1" in an imported transcript counts
# from 1 and is SPEAKER_00 here, and "speaker 1 of the webinar" is nobody.
_SPEAKER_LABEL_RE = re.compile(r"\bSPEAKER_0*(\d+)\b", re.I)


def _naming(session: Any) -> Callable[[str], str]:
    """Puts today's names where a text says "SPEAKER_03". The AI wrote its
    texts with the names there were then."""
    names: Dict[int, str] = {}
    for label, speaker in (getattr(session, "speakers", None) or {}).items():
        match = _SPEAKER_LABEL_RE.fullmatch(str(label))
        name = (getattr(speaker, "display_name", "") or "").strip()
        # An address is not for the hub, also where someone typed it.
        if match and not is_unnamed(name) and "@" not in name:
            names[int(match.group(1))] = name
    return lambda text: _SPEAKER_LABEL_RE.sub(
        lambda m: names.get(int(m.group(1)), m.group(0)), text)


def _attendees(session: Any) -> List[Dict[str, str]]:
    people = meeting_people(
        [getattr(s, "display_name", "")
         for s in (getattr(session, "speakers", None) or {}).values()],
        getattr(session, "attendees", None),
        getattr(session, "organizer", "") or "")
    return [{"name": name[:120], **({} if spoke else {"role": "invited"})}
            for name, spoke in people][:50]


def _counted(lines: List[str], what: str) -> List[str]:
    """At most 20 entries. When there are more, the last one says so."""
    if len(lines) <= 20:
        return lines
    return lines[:19] + [f"{len(lines) - 19} more {what} are in Meeting Recorder"]


def _with_reason(decision: str, reason: str) -> str:
    """The record's line for a decision, with why it was taken as far as
    there is room. The record is the only place the hub gets the reason."""
    room = _MAX_ENTRY - len(decision) - len(" (why: )")
    if not reason or room < min(len(reason), _MIN_REASON):
        return decision[:_MAX_ENTRY]
    return f"{decision} (why: {_short_title(_squeezed(reason), room)})"


def _build_session_payload(
    session: Any, workspace_id: str, project_id: str
) -> Dict[str, Any]:
    """Map Meeting Recorder's structured extraction to Hub `record_session` args."""
    title = (getattr(session, "display_name", "") or "").strip()
    sid = (getattr(session, "session_id", "") or "").strip()
    goal = (f"Meeting: {title}" if title else f"Meeting session {sid}")[:500]

    named = _naming(session)
    done = _summary_lines(named(getattr(session, "summary", None) or ""))
    if not done:
        done = [f"Recorded and processed meeting {title or sid}"[:500]]

    decisions: List[str] = []
    for d in getattr(session, "decisions_struct", None) or []:
        t = (getattr(d, "title", "") or "").strip()
        dec = (getattr(d, "decided", "") or "").strip()
        text = f"{t}: {dec}" if (t and dec) else (t or dec)
        if text:
            decisions.append(_with_reason(
                named(text), named((getattr(d, "rationale", "") or "").strip())))
    decisions = _counted(decisions, "decisions")
    if not decisions:
        decisions = _counted(
            _plain_lines(getattr(session, "decisions", None)), "decisions")

    open_questions: List[str] = []
    for q in getattr(session, "open_questions", None) or []:
        if (getattr(q, "status", "open") or "open").lower() != "open":
            continue
        t = (getattr(q, "text", "") or "").strip()
        if t:
            open_questions.append(t[:500])
    open_questions = _counted(open_questions, "open questions")

    next_steps: List[str] = []
    for item in getattr(session, "action_items_struct", None) or []:
        if (getattr(item, "status", "open") or "open").lower() != "open":
            continue
        t = (getattr(item, "text", "") or "").strip()
        owner = (getattr(item, "owner", "") or "").strip()
        if t:
            line = f"{owner}: {t}" if owner else t
            next_steps.append(line[:500])
    next_steps = _counted(next_steps, "action items")
    if not next_steps:
        next_steps = _counted(
            _plain_lines(getattr(session, "action_items", None)), "action items")
    if not next_steps:
        next_steps = ["Review meeting outcomes and follow-ups"]

    args: Dict[str, Any] = {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "tool": "other",
        "kind": "meeting",
        "goal": goal,
        "done": done,
        "next_steps": [named(s)[:_MAX_ENTRY] for s in next_steps],
    }
    if decisions:
        args["decisions"] = [named(s)[:_MAX_ENTRY] for s in decisions]
    if open_questions:
        args["open_questions"] = [
            named(s)[:_MAX_ENTRY] for s in open_questions]
    attendees = _attendees(session)
    if attendees:
        args["attendees"] = attendees
    started = _to_iso_utc(getattr(session, "started_at", None))
    ended = _to_iso_utc(getattr(session, "ended_at", None))
    if started:
        args["started_at"] = started
    if ended:
        args["ended_at"] = ended
    if sid:
        args["links"] = [{"system": "other", "id": _record_id(sid)}]
    return args


def _item_text(item: Any) -> str:
    """What an action item is told apart by."""
    return (getattr(item, "text", "") or "").strip()


def _short_title(text: str, limit: int) -> str:
    """At most ``limit`` characters, ending with a whole word."""
    if len(text) <= limit:
        return text
    head, space, _ = text[:limit].rpartition(" ")
    return (head if space else text[:limit - 1]).rstrip() + "…"


def _record_bytes(args: Dict[str, Any]) -> int:
    """What the hub counts of a record. The attendees have their own limit."""
    counted = {**_RECORD_DEFAULTS,
               **{k: v for k, v in args.items() if k != "attendees"}}
    return len(json.dumps(counted, ensure_ascii=False, separators=(",", ":"))
               .encode("utf-8", "replace"))


def _fit_record(args: Dict[str, Any], tasks: bool) -> Dict[str, Any]:
    """``args`` as they are, or cut to what the hub takes in one record: it
    refuses a longer one whole. With ``tasks`` the action items are hub
    tasks too, with their whole text, so they are shortened first. Then
    the end of the summary goes, and where that is not enough, every entry
    is shortened, in coarse steps: finer ones would drop summary lines to
    save a few characters of a decision."""
    if _record_bytes(args) <= _MAX_RECORD_BYTES:
        return args
    if tasks:
        args = {**args, "next_steps": [
            _short_title(s, 160) for s in args["next_steps"]]}
    for width in (_MAX_ENTRY, 300, 200, 120, 60, 20):
        cut = {**args, **{
            key: [_short_title(s, width) for s in args[key]]
            for key in ("done", "next_steps", "decisions", "open_questions")
            if key in args}}
        lines = cut["done"]
        for kept in range(len(lines), min(_MIN_DONE, len(lines)) - 1, -1):
            cut["done"] = lines[:kept] + [_REST] * (kept < len(lines))
            if _record_bytes(cut) <= _MAX_RECORD_BYTES:
                return cut
    return cut


def _task_args(item: Any, record: str, recorder_project: str) -> Dict[str, Any]:
    """An action item as a hub task: in the backlog, for a person to take
    up. ``record`` is where the meeting is found."""
    text = _item_text(item)
    owner = (getattr(item, "owner", "") or "").strip()
    due = (getattr(item, "due", None) or "").strip()
    args: Dict[str, Any] = {
        "title": text,
        "status": "backlog",
        "tags": [_TASK_TAG],
    }
    about = [line for line, value in (
        (f"Project: {recorder_project}", recorder_project),
        (f"Owner: {owner}", owner),
        (f"Meeting: {record}", record),
    ) if value]
    if about:
        args["description"] = "\n".join(about)
    if due and _ISO_DATE_RE.match(due):
        args["due_date"] = due
    return args


def _is_account(owner: str, email: str) -> bool:
    """Whether an action's owner is the person with this address: the
    words of the name are those before the @, in any order. The recorder
    calls whoever speaks into its own microphone "You"."""
    if not email or not owner:
        return False
    if owner.casefold() == OWNER_SPEAKER_DISPLAY_NAME.casefold():
        return True

    def plain(words: Iterable[str]) -> Set[str]:
        """Without accents, hyphens and apostrophes: addresses have none."""
        return {"".join(c for c in unicodedata.normalize("NFKD", word)
                        if c.isalpha()).casefold() for word in words} - {""}
    words = plain(re.split(r"[._]", email.partition("@")[0]))
    return len(words) > 1 and words == plain(_name_tokens(owner))


def _context_key(scope: str, client: str) -> str:
    """What pulled hub context is kept under."""
    return f"{scope}:{_norm_name(client)}" if scope == CONNECTION_KEY else scope


@dataclass(frozen=True)
class _Target:
    """Where a session's outcomes go."""
    scope: str
    binding: Dict[str, Any]
    client: str
    workspace_id: str
    project_id: str
    is_new: bool   # created for this push, so it holds nothing yet
    # Why it is not known yet whether this is the right project. Nothing is
    # sent then: it would be sent again to the right one.
    unsettled: Optional[HubTransient] = None

    @property
    def ledger_key(self) -> str:
        return f"{self.workspace_id}/{self.project_id}"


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
        # The records of the hub projects asked about: (when, rows).
        self._records_cache: Dict[Tuple[str, str, str],
                                  Tuple[float, List[Dict[str, Any]]]] = {}
        # The meetings the hub had when it was last asked for those sent
        # from elsewhere: link -> (whether it has an id, its number, its
        # actions).
        self._earlier: Dict[
            Tuple[str, str, str],
            Tuple[float, Dict[str, Tuple[bool, str, List[Any]]]]] = {}
        self._ctx_lock = threading.Lock()
        # Projects seen since the start to be the one their client uses.
        self._settled: Set[str] = set()
        self._session_locks: Dict[str, threading.Lock] = {}
        self._session_locks_guard = threading.Lock()
        self._rpc_ids = itertools.count(1)
        self._ledger = HubLedger(self._dir)
        # Whose token it is: (the token's hash, email).
        self._account: Tuple[str, str] = ("", "")

    def _account_email(self, hub_url: str, token: str) -> str:
        """The hub's address for the person whose token this is, or "". A
        task without it still says who the owner is, so nothing waits for
        this or fails with it."""
        known_by = hashlib.sha256(token.encode("utf-8")).hexdigest()
        account_of, email = self._account
        if account_of != known_by:
            try:
                account = json.loads(self._call_mcp_tool(
                    hub_url, token, "whoami", {}, timeout_s=10))
            except (HubPermanent, HubTransient, HubBindingBroken, ValueError):
                return ""
            found = account.get("email") if isinstance(account, dict) else None
            email = found if isinstance(found, str) else ""
            self._account = (known_by, email)
        return email

    def _session_lock(self, key: str) -> threading.Lock:
        """One lock per meeting or client, kept for good: dropped while
        somebody was about to take it, two pushes of one meeting ran at
        once."""
        if not key:
            return threading.Lock()
        with self._session_locks_guard:
            return self._session_locks.setdefault(key, threading.Lock())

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
        write_text_atomic(
            self._path, json.dumps(data, ensure_ascii=False, indent=2))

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
        hub_url = clean_hub_url(hub_url)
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
            if not secrets.set_token(
                    _TOKEN_KEY_FMT.format(scope=scope), token.strip(), hub_url):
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
                "pushed_sessions": existing_pushed,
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
            secrets.forget_token(_TOKEN_KEY_FMT.format(scope=scope))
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
        hub_url = clean_hub_url(hub_url)
        err = _base_url_error(hub_url)
        if err:
            raise ValueError(f"Hub address {err}")
        token = (token or "").strip()
        token_key = _TOKEN_KEY_FMT.format(scope=CONNECTION_KEY)
        if not token:
            with self._lock:
                existing = self._read().get(CONNECTION_KEY) or {}
            if (existing.get("hubUrl") or "").strip().rstrip("/") == hub_url:
                token = (secrets.get_token(token_key, hub_url) or "").strip()
        if not token:
            raise ValueError("Personal access token is required")

        ws_id, ws_name = self._find_personal_workspace(
            hub_url, token, (workspace_id or "").strip()
        )
        # Proves the token can read the workspace before anything is saved.
        self._list_projects(hub_url, token, ws_id)

        with self._lock:
            data = self._read(raise_on_error=True, recover_corrupt=True)
            if not secrets.set_token(token_key, token, hub_url):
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
            steps = dict(existing.get("pushed_steps") or {}) if same else {}
            noted_for = dict(existing.get("notedFor") or {}) if same else {}
            by_project: Dict[str, Dict[str, str]] = {}
            client_projects = (
                dict(existing.get("clientProjects") or {}) if same else {}
            )
            for key in [k for k in data if k != CONNECTION_KEY]:
                old = data.pop(key)
                secrets.forget_token(_TOKEN_KEY_FMT.format(scope=key))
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
                for sid, entry in (old.get("pushed_steps") or {}).items():
                    steps.setdefault(sid, entry)
                client = _norm_name(old.get("client") or "")
                project_id_ = (old.get("projectId") or "").strip()
                for sid in (*(old.get("pushed_sessions") or []),
                            *(old.get("pushed_items") or {}),
                            *(old.get("pushed_steps") or {})):
                    noted_for.setdefault(sid, project_id_)
                if not client or not project_id_:
                    continue
                entry = {
                    "projectId": project_id_,
                    "projectName": (old.get("projectName") or "").strip(),
                }
                if (old.get("project") or "").strip():
                    by_project.setdefault(client, {})[project_id_] = entry
                else:
                    client_projects.setdefault(client, entry)
            # A client bound only through its projects keeps its hub
            # project when they all had the same one.
            for client, entries in by_project.items():
                if len(entries) == 1:
                    client_projects.setdefault(
                        client, next(iter(entries.values())))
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
                "pushed_sessions": pushed,
                "pushed_items": items,
                "pushed_steps": steps,
                # Left out while nothing is known, so that a connection
                # made by 2.91 is still looked at by place_old_notes().
                **({"notedFor": noted_for}
                   if noted_for or "notedFor" in existing else {}),
                "clientProjects": client_projects,
            }
            self._write(data)
        self.clear_context_cache()
        return self.connection_status()

    def disconnect(self) -> bool:
        with self._lock:
            data = self._read(raise_on_error=True, recover_corrupt=True)
            secrets.forget_token(_TOKEN_KEY_FMT.format(scope=CONNECTION_KEY))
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
            "token_present": bool(self._token(CONNECTION_KEY, conn)),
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
        return _parse_projects(self._list_projects_text(
            hub_url, token, workspace_id, timeout_s=timeout_s, scope=scope))

    def _list_projects_text(
        self, hub_url: str, token: str, workspace_id: str, *,
        timeout_s: float = _HTTP_TIMEOUT_S, scope: Optional[str] = None,
    ) -> str:
        try:
            return self._call_mcp_tool(
                hub_url, token, "use_tool",
                # Paused and archived ones as well. Left out, a client whose
                # project is paused got a second one of the same name.
                {"name": "list_projects", "arguments": {
                    "workspace_id": workspace_id, "include_archived": True}},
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

    @staticmethod
    def _projects_in_use(conn: Dict[str, Any]) -> set:
        return {
            str(v.get("projectId") or "").strip()
            for v in (conn.get("clientProjects") or {}).values()
            if isinstance(v, dict)}

    def _projects_sent_to(self, conn: Dict[str, Any]) -> Set[str]:
        """The projects of the workspace that have meetings from here."""
        ws_id = (conn.get("workspaceId") or "").strip()
        noted = {str(pid) for pid in (conn.get("notedFor") or {}).values()}
        return noted | {
            pid for ws, _, pid in (t.partition("/") for t in self._ledger.targets())
            if ws == ws_id}

    def _projects_named(
        self, hub_url: str, token: str, ws_id: str, name: str, *,
        timeout_s: float = _HTTP_TIMEOUT_S, scope: Optional[str] = None,
    ) -> List[str]:
        """The workspace's projects with this name, the one to use first:
        active before paused before archived, then the oldest.

        Fails when that cannot be found out: taken for "there is none",
        the client would get a second project and all its meetings again."""
        want = _norm_name(name)
        text = self._list_projects_text(
            hub_url, token, ws_id, timeout_s=timeout_s, scope=scope)
        if text.strip().rstrip(".").lower() == "no projects found":
            return []
        projects = _parse_projects(text)
        ids = [pid for pid, pname in projects if _norm_name(pname) == want]
        if not ids or len(projects) >= _PROJECTS_LISTED:
            older = self._older_named(
                hub_url, token, ws_id, name, timeout_s=timeout_s, scope=scope)
            ids += [pid for pid in older if pid not in ids]
        if len(ids) < 2:
            return ids
        order = ("active", "paused", "archived")
        rank = {}
        for pid in ids:
            status = self._project_status(
                hub_url, token, ws_id, pid, timeout_s=timeout_s, scope=scope)
            rank[pid] = (order.index(status) if status in order
                         else len(order), _project_number(pid))
        return sorted(ids, key=rank.__getitem__)

    def _older_named(
        self, hub_url: str, token: str, ws_id: str, name: str, *,
        timeout_s: float = _HTTP_TIMEOUT_S, scope: Optional[str] = None,
    ) -> List[str]:
        found = _parse_named(*self._call_mcp_tool_raw(
            hub_url, token, "get_context",
            {"workspace_id": ws_id, "query": name},
            timeout_s=timeout_s, scope=scope), ws_id, name)
        if found is None:
            raise HubPermanent(
                "Context Hub's answer about a project's name was not understood")
        return found

    def _project_status(
        self, hub_url: str, token: str, ws_id: str, project_id: str, *,
        timeout_s: float = _HTTP_TIMEOUT_S, scope: Optional[str] = None,
    ) -> str:
        text = self._call_mcp_tool(
            hub_url, token, "get_context",
            {"workspace_id": ws_id, "project_id": project_id},
            timeout_s=timeout_s, scope=scope)
        try:
            text = str(json.loads(text)["markdown"])
        except (ValueError, TypeError, KeyError, RecursionError):
            pass    # the text itself, then
        found = _CONTEXT_STATUS_RE.search(text.split("\n## ", 1)[0])
        return found.group(1) if found else ""

    def _back_to_the_original(
        self, conn: Dict[str, Any], client: str, entry: Dict[str, Any]
    ) -> str:
        """The project to use for a client that is on ``entry``: an older
        one of the same name when there is one, else that one.

        2.92.1 and before took a project that was no longer listed for a
        deleted one, and made another of the same name. What each of the
        two was sent is noted per project, so nothing goes twice. Only one
        that has meetings from here: another of that name can be about
        something else. Looked at once per start for each client.

        Fails with HubTransient when it is to be tried again."""
        current = entry["projectId"].strip()
        name = str(entry.get("projectName") or "").strip()
        if not name or current in self._settled:
            return current
        ws_id = (conn.get("workspaceId") or "").strip()
        try:
            hub_url, token = self._credentials(CONNECTION_KEY, conn)
            ids = self._older_named(hub_url, token, ws_id, name)
            older = sorted(
                (pid for pid in ids
                 if _project_number(pid) < _project_number(current)
                 and pid not in self._projects_in_use(conn)),
                key=_project_number)
            if older:
                had = self._projects_sent_to(conn)
                older = [pid for pid in older if pid in had]
            best = next((pid for pid in older if self._project_status(
                hub_url, token, ws_id, pid) == "active"), current)
        except (HubPermanent, HubBindingBroken, ValueError) as e:
            logger.info(f"context hub: not looked for an older project: {e}")
            return current
        if best != current:
            moved = False

            def change(kept: Dict[str, Any]) -> None:
                # Not when the client was renamed or deleted meanwhile.
                nonlocal moved
                now = {"clientProjects": kept}
                if (_client_project(now, client, self._client_name(client))
                        == entry and best not in self._projects_in_use(now)):
                    kept[_norm_name(client)] = {
                        "projectId": best, "projectName": name}
                    moved = True
            self._edit_client_projects(change)
            if not moved:
                raise HubTransient("the client changed while it was looked up")
            logger.info(f"context hub: back from {current} to {best}, the "
                        f"older project of the same name")
        self._settled.add(best)
        return best

    def _edit_client_projects(self, change) -> None:
        with self._lock:
            data = self._read()
            conn = data.get(CONNECTION_KEY)
            if not isinstance(conn, dict):
                return
            before = dict(conn.get("clientProjects") or {})
            after = dict(before)
            change(after)
            if after != before:
                conn["clientProjects"] = after
                self._write(data)

    def _remember_client_project(
        self, client: str, project_id: str, project_name: str
    ) -> None:
        def change(kept: Dict[str, Any]) -> None:
            kept[_norm_name(client)] = {
                "projectId": project_id, "projectName": project_name}
        self._edit_client_projects(change)

    def _forget_client_project(self, client: str) -> None:
        with self._lock:
            conn = self._read().get(CONNECTION_KEY)
        if not isinstance(conn, dict):
            return
        entry = _client_project(conn, client, self._client_name(client))

        def change(kept: Dict[str, Any]) -> None:
            for key in [k for k, v in kept.items() if v == entry]:
                del kept[key]
        self._edit_client_projects(change)

    def has_old_notes(self) -> bool:
        """Whether 2.91 left notes that place_old_notes() has not seen."""
        with self._lock:
            conn = self._read().get(CONNECTION_KEY)
        return isinstance(conn, dict) and "notedFor" not in conn and any(
            conn.get(k) for k in ("pushed_sessions", "pushed_items",
                                  "pushed_steps"))

    def place_old_notes(self, client_of: Dict[str, str]) -> None:
        """Add to 2.91's notes which hub project each meeting went to: the
        one of the client it has now (``client_of``, by session id). Done
        at the first start after the update, before a meeting is moved to
        another client, whose project would then count as having it. A
        meeting whose client has no project here stays out: where it went
        is not known, and _sent() then takes the careful view."""
        with self._lock:
            data = self._read()
            conn = data.get(CONNECTION_KEY)
            if not isinstance(conn, dict) or "notedFor" in conn:
                return
            noted = set(conn.get("pushed_sessions") or [])
            for key in ("pushed_items", "pushed_steps"):
                noted.update(conn.get(key) or {})
            placed: Dict[str, str] = {}
            for sid in noted:
                if sid not in client_of:
                    continue
                client = client_of[sid] or ""
                entry = _client_project(conn, client, self._client_name(client))
                if entry or not client.strip():
                    placed[sid] = str(
                        (entry or {}).get("projectId") or "").strip()
            conn["notedFor"] = placed
            self._write(data)

    def client_renamed(self, old: str, new: str) -> None:
        """Keep a renamed client on the hub project it has. Merged into a
        client that has one, its meetings go to that one."""
        with self._lock:
            conn = self._read().get(CONNECTION_KEY)
        if not isinstance(conn, dict):
            return
        entry = _client_project(conn, old, old)
        if entry is None:
            return
        has_own = _client_project(conn, new, new) not in (None, entry)

        def change(kept: Dict[str, Any]) -> None:
            for key in (_norm_name(old), scope_key(old)):
                if kept.get(key) == entry:
                    del kept[key]
            if not has_own:
                kept[_norm_name(new)] = entry
        self._edit_client_projects(change)
        self.clear_context_cache()

    def client_deleted(self, client: str) -> None:
        """Forget which hub project the client has. Only for this client:
        two that were connected to one project in 2.90 still share it."""
        def change(kept: Dict[str, Any]) -> None:
            for key in (_norm_name(client), scope_key(client)):
                entry = kept.get(key)
                if entry is not None and entry == _client_project(
                        {"clientProjects": kept}, client, client):
                    del kept[key]
        self._edit_client_projects(change)
        self.clear_context_cache()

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
        made: Optional[List[str]] = None,
    ) -> str:
        """The hub project a client's meetings go to: the one it used last,
        else the workspace's project with the client's name, else (when
        create) a new project with that name, whose id is also put in
        ``made``. "" when there is none."""
        name = self._client_name(client, session_client)
        kept = _client_project(conn, client, name)
        if kept:
            return kept["projectId"].strip()
        ws_id = (conn.get("workspaceId") or "").strip()
        scope = CONNECTION_KEY if create else None
        lock = self._session_lock(f"client:{_norm_name(client)}")
        # A push that is creating the project can take a while, and a
        # prep brief or the live Co-Pilot does not wait for that.
        if not lock.acquire(timeout=-1 if create else timeout_s):
            return ""
        try:
            # Another push may have resolved it while this one waited.
            with self._lock:
                fresh = (self._read().get(CONNECTION_KEY) or {})
            kept = _client_project(fresh, client, name)
            if kept:
                return kept["projectId"].strip()
            def named(wanted: str) -> List[str]:
                return self._projects_named(
                    hub_url, token, ws_id, wanted,
                    timeout_s=timeout_s, scope=scope)
            # Not one that another client uses. A client that was renamed
            # keeps its project under the old name, and a new client with
            # that name is somebody else.
            taken = self._projects_in_use(fresh)
            found = named(name)
            free = [pid for pid in found if pid not in taken]
            if free:
                self._remember_client_project(client, free[0], name)
                return free[0]
            if not create:
                return ""
            hub_name, number = name, 2
            while found:
                hub_name, number = f"{name} ({number})", number + 1
                found = named(hub_name)
                # Made for this client, and the answer got lost. One that
                # has meetings already is another client's of that name.
                free = [pid for pid in found if pid not in taken
                        and pid not in self._projects_sent_to(fresh)]
                if free:
                    self._remember_client_project(client, free[0], hub_name)
                    return free[0]
            want = _norm_name(hub_name)
            reply = self._call_mcp_tool(
                hub_url, token, "use_tool",
                {"name": "upsert_project", "arguments": {
                    "workspace_id": ws_id,
                    "name": hub_name,
                    "description": (
                        f"Meetings recorded for {name} with Meeting Recorder: "
                        "summaries, open action items and decisions."
                    ),
                }},
                scope=CONNECTION_KEY,
            )
            pid = next(
                (pid for pid, pname in self._list_projects(
                    hub_url, token, ws_id, scope=CONNECTION_KEY)
                 if _norm_name(pname) == want), "")
            if not pid:
                m = re.search(r"\bP-[1-9][0-9]*\b", reply or "")
                if not m:
                    raise HubPermanent(
                        f"Context Hub created no project named {hub_name!r}"
                    )
                pid = m.group(0)
            self._remember_client_project(client, pid, hub_name)
            if made is not None:
                made.append(pid)
            return pid
        finally:
            lock.release()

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
                entry["token_present"] = bool(self._token(scope, entry))
                # The per-item ledger can hold hundreds of sessions; the
                # settings screen needs only how many meetings went up.
                entry["pushed_count"] = len(entry.get("pushed_sessions") or [])
                for k in ("pushed_items", "pushed_steps", "notedFor"):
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
        return bool(self._token(scope, binding))

    def _hub_address(self, binding: Dict[str, Any]) -> str:
        return clean_hub_url(binding.get("hubUrl") or self._get_hub_url() or "")

    def _token(self, scope: str, binding: Dict[str, Any]) -> str:
        """The binding's access token, if this machine has one for the
        hub the binding names."""
        return secrets.get_token(
            _TOKEN_KEY_FMT.format(scope=scope), self._hub_address(binding)
        ) or ""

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
                    b["pushed_sessions"] = pushed
                    # Its ledger has taken over what an earlier build
                    # noted here.
                    steps = dict(b.get("pushed_steps") or {})
                    steps.pop(session_id, None)
                    b["pushed_steps"] = steps
            self._write(data)

    def _save_sent(self, target: "_Target", session_id: str, sent: Sent) -> None:
        """Note what has been sent for one session, after every call. A
        retry after a 503 mid-push, a forced re-sync and a re-processed
        meeting all read this, so none of them creates a second hub record
        for something already sent."""
        if not session_id:
            return
        try:
            self._ledger.save(session_id, target.ledger_key, sent)
        except (OSError, ValueError) as e:
            # Not retried: without the note a retry sends everything again.
            raise HubPermanent(
                f"could not note what was sent for {session_id}: {e}") from e

    def _sent(
        self,
        target: "_Target",
        sid: str,
        *,
        session_fp: str,
        open_items: List[Any],
    ) -> Sent:
        """What the hub project already holds for this session.

        Read from the session's own ledger. Builds up to 2.91 kept one in
        the bindings file (``pushed_items``), or only that the session was
        sent (``pushed_sessions``: every current item is taken as sent),
        or how far an interrupted push got (``pushed_steps``, mapped onto
        the current items). None of those says to which project; that is
        worked out once, by place_old_notes(). Until then they do not count
        for a project that was created just now.
        """
        if not sid:
            return nothing_sent()
        noted = self._ledger.sent(sid, target.ledger_key)
        binding = target.binding
        project = (binding.get("notedFor") or {}).get(sid)
        # Its own note counts, unless that is only about other projects and
        # the older one is about this: a meeting that was moved and is back.
        if noted is not None and (
                noted != nothing_sent() or project != target.project_id):
            return noted
        if target.is_new if project is None else project != target.project_id:
            return nothing_sent()
        entry = as_sent((binding.get("pushed_items") or {}).get(sid))
        if entry is not None:
            return entry

        task_fps = [_item_fingerprint(getattr(i, "text", "")) for i in open_items]
        if sid in (binding.get("pushed_sessions") or []):
            return {**nothing_sent(), "session": session_fp, "tasks": task_fps}

        steps = (binding.get("pushed_steps") or {}).get(sid)
        if not isinstance(steps, dict):
            return nothing_sent()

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
        return {
            **nothing_sent(),
            "session": session_fp if steps.get("session") else "",
            "tasks": _mapped(steps.get("tasks"), task_fps, legacy_tasks),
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
                text = _read_reply(resp, rpc_id, timeout_s)
                status = resp.status
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                text = e.read().decode("utf-8", "replace")
            except Exception:
                text = ""
        except Exception as e:
            message = f"Context Hub unreachable: {self._redact(str(e), token)}"
            # No address or no connection: nothing left this computer.
            if isinstance(getattr(e, "reason", None),
                          (socket.gaierror, ConnectionRefusedError)):
                raise _unsent(message)
            raise HubTransient(message)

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
            message = f"Context Hub returned {status}: {detail}"
            # 429: turned away before it was looked at.
            raise _unsent(message) if status == 429 else HubTransient(message)
        if status < 200 or status >= 300:
            if scope:
                self._record_result(scope, ok=False, note=f"{status} — {detail}")
            raise HubPermanent(f"Context Hub rejected {tool_name} ({status}): {detail}")

        try:
            parsed = json.loads(text)
        except ValueError as e:
            raise HubTransient(f"Context Hub returned invalid JSON: {e}")
        if not isinstance(parsed, dict):
            raise HubTransient("Context Hub returned something other than a reply")

        if parsed.get("error"):
            error = parsed["error"]
            message = error.get("message") if isinstance(error, dict) else None
            msg = self._redact(str(message or error), token)[:300]
            if scope:
                self._record_result(scope, ok=False, note=f"hub error — {msg}")
            raise HubPermanent(f"Context Hub RPC error on {tool_name}: {msg}")

        result = parsed.get("result")
        if not isinstance(result, dict):
            raise HubTransient("Context Hub returned a reply without a result")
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
        """Send the hub what it lacks of one processed session, and correct
        its record when that no longer says the same. ``force`` is what
        older callers pass; every push does all of it."""
        sid = (getattr(session, "session_id", "") or "").strip()
        with self._session_lock(sid):
            return self._push_session_locked(session, sid=sid)

    def _push_session_locked(
        self, session: Any, *, sid: str
    ) -> Dict[str, Any]:
        target = self._target(session)
        try:
            return self._send(session, target, sid=sid)
        except HubPermanent as e:
            # The client's project can have been deleted on the hub. Then
            # there is a new one, which has nothing of the client yet.
            if not self._project_is_gone(target, e):
                raise
            self._forget_client_project(target.client)
            return self._send(
                session, self._target(session), sid=sid)

    def _target(self, session: Any) -> "_Target":
        """Where a session goes."""
        client = (getattr(session, "client", "") or "").strip().lower()
        project = (getattr(session, "project", "") or "").strip().lower()
        scope, binding = self._resolve_scope(client, project)
        if not scope or not binding or not binding.get("enabled"):
            raise HubPermanent("no enabled Context Hub binding for this scope")
        if binding.get("broken"):
            raise HubBindingBroken(
                binding.get("broken_reason") or "binding marked broken"
            )
        is_new = False
        unsettled: Optional[HubTransient] = None
        if scope == CONNECTION_KEY:
            # Every client shares the connection; the client picks the
            # hub project (named after it, created on first push).
            name = self._client_name(client, getattr(session, "client", "") or "")
            kept = _client_project(binding, client, name)
            if kept:
                try:
                    proj_id = self._back_to_the_original(binding, client, kept)
                except HubTransient as e:
                    proj_id, unsettled = kept["projectId"].strip(), e
            else:
                hub_url, token = self._credentials(scope, binding)
                made: List[str] = []
                proj_id = self._project_for_client(
                    binding, hub_url, token, client,
                    session_client=getattr(session, "client", "") or "",
                    made=made,
                )
                is_new = proj_id in made
                self._settled.add(proj_id)
        else:
            proj_id = (binding.get("projectId") or "").strip()
        ws_id = (binding.get("workspaceId") or "").strip()
        if not ws_id or not proj_id:
            raise HubPermanent("Context Hub binding is missing workspaceId or projectId")
        return _Target(scope, binding, client, ws_id, proj_id, is_new, unsettled)

    def _credentials(
        self, scope: str, binding: Dict[str, Any]
    ) -> Tuple[str, str]:
        url = self._hub_address(binding)
        err = _base_url_error(url)
        if err:
            raise HubPermanent(f"Context Hub URL {err}")
        token = self._token(scope, binding)
        if not token:
            raise HubPermanent(
                "no token on this device for this hub address: "
                "enter it in Settings, Context Hub"
            )
        return url, token

    def _project_is_gone(
        self, target: "_Target", error: Exception,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> bool:
        """Whether the hub no longer has the project a client uses, after
        it refused a call about it with ``error``. False when that cannot
        be found out."""
        if target.scope != CONNECTION_KEY or target.is_new:
            return False
        # Asked about the project itself. The list of projects leaves out
        # older ones, and those are not gone.
        try:
            hub_url, token = self._credentials(target.scope, target.binding)
            self._call_mcp_tool(
                hub_url, token, "use_tool",
                {"name": "get_project_brief", "arguments": {
                    "workspace_id": target.workspace_id,
                    "project_id": target.project_id}},
                timeout_s=timeout_s)
        except HubPermanent as e:
            why = str(e).lower()
            gone = "not found" in why and re.search(
                rf"\b{re.escape(target.project_id.lower())}\b", why) is not None
            if gone:
                logger.info(f"context hub: {target.project_id} was deleted "
                            f"there ({error})")
            return gone
        except (HubTransient, HubBindingBroken, ValueError):
            pass
        return False

    def _send(
        self, session: Any, target: "_Target", *, sid: str
    ) -> Dict[str, Any]:
        # The hub project is the client, so the recorder project it was
        # filed under travels with the record.
        recorder_project = (
            (getattr(session, "project", "") or "").strip()
            if target.scope == CONNECTION_KEY else ""
        )
        open_items = [
            item for item in (getattr(session, "action_items_struct", None) or [])
            if (getattr(item, "status", "open") or "open").lower() == "open"
            and (getattr(item, "text", "") or "").strip()
        ][:_MAX_TASKS_PER_SESSION]
        session_args = _build_session_payload(
            session, target.workspace_id, target.project_id)
        if recorder_project:
            session_args["goal"] = (
                f"Meeting ({recorder_project}): "
                + session_args["goal"].removeprefix("Meeting: ")
            )[:500]
        session_fp = _payload_fingerprint(session_args)
        sent = self._sent(
            target, sid,
            session_fp=session_fp, open_items=open_items,
        )

        # The session record goes once, and is corrected when what it would
        # say has changed: processed again, renamed, a speaker named.
        send_session = sent["session"] != session_fp
        held_back = ""
        remarks: List[str] = []
        named = _naming(session)
        new: List[Tuple[str, Any]] = []
        seen = set(sent["tasks"])
        for item in open_items:
            fp = _item_fingerprint(_item_text(item))
            if fp not in seen:
                seen.add(fp)
                new.append((fp, item))

        if not (send_session or new):
            # Nothing the hub lacks. Note the migrated ledger so the next
            # push does not have to work it out again.
            self._save_sent(target, sid, sent)
            return {
                "skipped": True,
                "reason": "already_pushed",
                "session_id": sid,
                "session_pushed": False,
                "tasks_created": 0,
                "refused": 0,
                "problem": "",
            }

        if target.unsettled:
            self._record_result(
                target.scope, ok=False,
                note=f"waiting to find the client's project: {target.unsettled}")
            raise target.unsettled
        hub_url, token = self._credentials(target.scope, target.binding)
        # Before anything is sent: a note that can't be written stops the
        # push here, not after the hub has something nobody remembers.
        self._save_sent(target, sid, sent)
        if sid and not target.is_new and sent == nothing_sent():
            self._find_earlier(hub_url, token, target, sid, sent, new, named)
            new = [(fp, item) for fp, item in new if fp not in sent["tasks"]]
        if send_session:
            # Fitted here and not before: the fingerprint is of all the
            # meeting says, so a change in what was cut counts too.
            held_back = self._put_record(
                hub_url, token, target, sid,
                _fit_record(session_args, bool(open_items)), sent, remarks)
            if held_back:
                send_session = False
            elif remarks:
                # Noted when the push is through: one that breaks off says
                # it again.
                send_session = False
            else:
                sent["session"] = session_fp
                sent.pop("sending", None)
            self._save_sent(target, sid, sent)

        created = unsure = 0
        refusals: List[HubPermanent] = []
        record = f"[[{sent['record']}]]" if sent.get("record") else sid
        account: Optional[str] = None     # asked for once, and only if needed
        for fp, item in new:
            noted = sent.get("sending_tasks", {}).get(fp)
            if noted:
                # Its last sending was cut off. It may be there.
                there = self._task_on_hub(hub_url, token, target, sid, *noted)
                if there is None:
                    unsure += 1
                    continue
                if there:
                    self._task_is_sent(target, sid, sent, fp)
                    continue
            args = {k: named(v) if isinstance(v, str) else v
                    for k, v in _task_args(
                        item, record, recorder_project).items()}
            # Only the account's own: the hub tells an assignee of each task.
            owner = named((getattr(item, "owner", "") or "").strip())
            if owner:
                if account is None:
                    account = self._account_email(hub_url, token)
                if _is_account(owner, account):
                    args["assignee_person"] = account
            # Cut after the names are in, and never without the rest.
            whole = args["title"]
            told = _task_marks(whole, record)
            args["title"] = told[0]
            if told[2] and not (args.get("description") or "").startswith(whole):
                args["description"] = "\n\n".join(
                    t for t in (whole, args.get("description")) if t)
            args.update(workspace_id=target.workspace_id,
                        project_id=target.project_id)
            try:
                was_there = self._create_task(
                    hub_url, token, target, sid, sent, fp, args, told)
            except HubPermanent as e:
                # One item the hub does not take is no reason to keep the
                # others from it. It is tried again with the next push.
                self._task_did_not_go(target, sid, sent, fp)
                refusals.append(e)
                continue
            except HubBindingBroken:
                self._task_did_not_go(target, sid, sent, fp)
                raise
            except HubTransient as e:
                if e.unsent:
                    self._task_did_not_go(target, sid, sent, fp)
                raise
            created += not was_there
            self._task_is_sent(target, sid, sent, fp)
        if (refusals and len(refusals) == len(new)
                and not (send_session or remarks)):
            raise refusals[0]

        if remarks:
            sent["session"] = session_fp
            sent.pop("sending", None)
            self._save_sent(target, sid, sent)

        problems = list(remarks)
        if held_back:
            problems.append(f"record not sent or not corrected yet: {held_back}")
        if unsure:
            problems.append(
                f"{unsure} task(s) may or may not have arrived and could not "
                "be looked up on the hub; looked up again with the next send")
        if refusals:
            problems.append(f"{len(refusals)} of {len(new)} items refused by "
                            f"the hub: {refusals[0]}")
        problem = "; ".join(problems)
        note = (f"session {sid}: {problem}" if problem
                else f"ok: session={sid} tasks={created}")
        self._record_result(target.scope, ok=True, note=note, session_id=sid or None)
        with self._ctx_lock:
            self._ctx_cache.pop(_context_key(target.scope, target.client), None)
        logger.info(f"context hub push {target.scope}: {note}")
        return {
            "skipped": False,
            "session_id": sid,
            "session_pushed": send_session,
            "tasks_created": created,
            "refused": len(refusals),
            "problem": problem,
        }

    def _find_earlier(
        self, hub_url: str, token: str, target: "_Target", sid: str,
        sent: Sent, items: List[Tuple[str, Any]], named: Callable[[str], str],
    ) -> None:
        """Look for a meeting that nothing is noted of, and put what the hub
        has of it into ``sent``. Up to 3.0.3 meetings went without an id,
        and the hub does not know those when they come again."""
        key = (hub_url, target.workspace_id, target.project_id)
        kept = self._earlier.get(key)
        # Read once for all meetings that are sent in a row. What is
        # recorded in the meantime has an id, or a note here.
        if not kept or time.monotonic() - kept[0] >= _EARLIER_TTL_S:
            records = self._records(hub_url, token, target)
            if records is None:
                why = ("the hub's list of meetings could not be read, so it "
                       f"is not known whether it has session {sid}")
                self._record_result(target.scope, ok=False, note=why)
                raise HubTransient(why)
            kept = (time.monotonic(), {
                str(link.get("id")): (
                    bool(r.get("externalId")), str(r["id"]),
                    r.get("nextSteps") or [])
                for r in records for link in r.get("links") or []
                if isinstance(link, dict)})
            self._earlier[key] = kept
        found = kept[1].get(_record_id(sid))
        if found is None:
            return
        has_id, record, steps = found
        # To be compared with what the meeting says now.
        sent["sending"] = "found"
        if not has_id:
            # The actions it lists went as tasks, without an id either. Of
            # another one it is not known: it is looked up before it goes.
            for fp, item in items:
                text = _item_text(item)
                owner = (getattr(item, "owner", "") or "").strip()
                if _is_listed((text, named(text)),
                              (owner, named(owner)), steps):
                    sent["tasks"].append(fp)
                else:
                    sent.setdefault("sending_tasks", {})[fp] = _task_marks(
                        named(text), f"[[{record}]]")
        self._save_sent(target, sid, sent)

    def _create_task(
        self, hub_url: str, token: str, target: "_Target", sid: str,
        sent: Sent, fp: str, args: Dict[str, Any], told: List[str],
    ) -> bool:
        """Make one task. True when the hub had it already."""
        def create(args: Dict[str, Any]) -> bool:
            try:
                reply = self._call_mcp_tool(
                    hub_url, token, "create_task", args, scope=target.scope)
            except HubPermanent as e:
                # Better a task of nobody's than none.
                if "assignee_person" not in args or _knows_no_ids(e):
                    raise
                return create({k: v for k, v in args.items()
                               if k != "assignee_person"})
            return bool(_WAS_THERE_RE.search(reply))
        if sid:
            try:
                return create({**args, "external_id": _task_id(sid, fp)})
            except HubPermanent as e:
                if not _knows_no_ids(e):
                    raise
        # This hub can't tell a repeat, so the task is noted before it goes,
        # with what tells it from others.
        sent.setdefault("sending_tasks", {})[fp] = told
        self._save_sent(target, sid, sent)
        return create(args)

    def _task_is_sent(self, target: "_Target", sid: str, sent: Sent,
                      fp: str) -> None:
        sent["tasks"].append(fp)
        self._task_did_not_go(target, sid, sent, fp)

    def _task_did_not_go(self, target: "_Target", sid: str, sent: Sent,
                         fp: str) -> None:
        """Take the item off what is on its way, and save the note."""
        pending = sent.get("sending_tasks", {})
        pending.pop(fp, None)
        if not pending:
            sent.pop("sending_tasks", None)
        self._save_sent(target, sid, sent)

    def _task_on_hub(
        self, hub_url: str, token: str, target: "_Target", sid: str,
        title: str, meeting: str, whole: str,
    ) -> Optional[bool]:
        """Whether the hub has the task with this title for this meeting.
        None when that cannot be found out; no second one is made then.

        Two meetings can have the same action, so a title is not proof: the
        description has to name the meeting, and hold the whole text where
        the title is cut."""
        # "<title> (<priority>) (<project>)", then what else the hub says of
        # it. The list has no filter for tags, so it is everybody's tasks.
        ours = re.compile(
            rf"{re.escape(_squeezed(title))} \([a-z]+\) "
            rf"\({re.escape(target.project_id)}\)")
        # By its record, or as earlier versions did by its own number.
        named_in = re.compile(
            rf"(?:{re.escape(meeting)}|: {re.escape(sid)})(?![\w-])")
        wanted: Dict[str, Any] = {
            "project_id": target.project_id, "status": list(_TASK_STATUSES),
            "limit": _LISTED}
        cursors: Set[str] = set()

        def ask(name: str, arguments: Dict[str, Any]) -> str:
            return self._call_mcp_tool(
                hub_url, token, "use_tool", {"name": name, "arguments": {
                    "workspace_id": target.workspace_id, **arguments}},
                scope=target.scope)
        try:
            while len(cursors) < _MAX_LISTS:
                reply = ask("list_tasks", wanted)
                if reply.strip() == _NO_TASKS:
                    return False
                rows = _TASK_LINE_RE.findall(reply)
                if not rows:
                    logger.warning("context hub: its list of tasks was not "
                                   "understood")
                    return None
                for task_id, rest in rows:
                    if not ours.match(_squeezed(rest)):
                        continue
                    detail = _task_text(ask("get_task", {"task_id": task_id}))
                    if (named_in.search(detail)
                            and _squeezed(whole) in _squeezed(detail)):
                        return True
                more = _MORE_RE.search(reply)
                if more is None:
                    return False
                if more.group(1) in cursors:
                    break
                cursors.add(more.group(1))
                wanted = {**wanted, "cursor": more.group(1)}
        except HubPermanent as e:
            logger.warning(f"context hub: a task could not be looked up: {e}")
            return None
        # The list did not come to an end, so the task may be further on.
        return None

    def _put_record(
        self, hub_url: str, token: str, target: "_Target", sid: str,
        session_args: Dict[str, Any], sent: Sent, remarks: List[str],
    ) -> str:
        """Record a meeting on the hub, or correct the record that is
        there: a second one would stand beside it. Returns what kept it
        from the hub, to be tried again, or "". What was left undone for
        good goes into ``remarks``."""
        before = sent.get("sending")
        record: Optional[Dict[str, Any]]
        if not (sent["session"] or before):
            if not self._record_once(
                    hub_url, token, target, sid, session_args, sent):
                return ""
            # Sent before, and the answer or the note of it got lost.
            record = self._record_with_id(hub_url, token, target, sid)
            if record is None:
                return "the hub has the record and did not show it"
        else:
            records = self._records(hub_url, token, target)
            if records is None:
                logger.warning("context hub: its list of meetings could not "
                               f"be read, so session {sid} is not sent or "
                               "corrected")
                return "the hub's list of meetings could not be read"
            record = self._record_of(records, sid)
            if record is None and not sent["session"]:
                # It did not arrive the first time.
                sent.pop("sending")
                return self._put_record(
                    hub_url, token, target, sid, session_args, sent, remarks)
        if record is None:
            # Deleted on the hub: no reason to record it again.
            logger.info(f"context hub: no record of session {sid} to correct")
            return ""
        sent["record"] = str(record.get("id") or "")
        version = record.get("version")
        if not isinstance(version, int):
            return "the hub did not say which version it has"
        known = sent.get("version", 1)
        # One further, and saying what we last tried to send: that was us,
        # and the answer got lost.
        mark = _mark_of(record)
        ours = version == known or bool(
            sent["session"] and version == known + 1 and mark == before)
        if not ours and not sent["session"] and mark == _args_mark(session_args):
            # Nothing is noted of it, and it says what we would. Later
            # corrections go on from here, unless who was there or a link
            # was put right by hand.
            if _same_people_and_links(record, session_args):
                sent["version"] = version
            return ""
        if not ours:
            remarks.append("the record was changed on the hub since this app "
                           "noted it, and is left as it is")
            return ""
        # A list that is left out would keep what it says now.
        fields: Dict[str, Any] = {
            "decisions": [], "open_questions": [], "attendees": [],
            **{k: v for k, v in session_args.items() if k in _CORRECTABLE}}
        sent["version"] = version
        # It is there, also when the answer to the first sending was lost.
        sent["session"] = sent["session"] or "listed"
        self._note_sending(target, sid, session_args, sent)
        try:
            self._call_mcp_tool(
                hub_url, token, "use_tool",
                {"name": "update_session", "arguments": {
                    "session_id": record["id"], "version": version,
                    "workspace_id": target.workspace_id, **fields}},
                scope=target.scope,
            )
        except HubBindingBroken:
            raise
        except HubPermanent as e:
            # Edited since it was listed, say. Its tasks still go.
            logger.warning(f"context hub: session {sid} not corrected: {e}")
            # It did not arrive, so a newer version is somebody's edit.
            sent.pop("sending", None)
            if before:
                sent["sending"] = before
            self._forget_records(target)
            return str(e)
        except HubTransient:
            self._forget_records(target)
            raise
        sent["version"] = version + 1
        record.update(version=version + 1, goal=fields["goal"],
                      done=fields["done"], nextSteps=fields["next_steps"])
        return ""

    def _record_once(
        self, hub_url: str, token: str, target: "_Target", sid: str,
        session_args: Dict[str, Any], sent: Sent,
    ) -> bool:
        """Record a meeting. True when the hub had it already, and then
        nothing of ``session_args`` was written."""
        def record(args: Dict[str, Any]) -> str:
            return self._call_mcp_tool(
                hub_url, token, "record_session", args, scope=target.scope)
        reply = None
        if sid:
            try:
                reply = record({**session_args, "external_id": _record_id(sid)})
            except HubPermanent as e:
                if not _knows_no_ids(e):
                    raise
            except HubTransient:
                # It may have arrived all the same.
                self._forget_records(target)
                raise
        if reply is None:
            # This hub can't tell a repeat. What is about to be sent is
            # noted first: an answer that got lost then looks like what it
            # is, and not like a meeting that was never recorded.
            self._note_sending(target, sid, session_args, sent)
            try:
                reply = record(session_args)
            except (HubTransient, HubPermanent, HubBindingBroken) as e:
                if not isinstance(e, HubTransient) or e.unsent:
                    # It is not there, so there is nothing to look for.
                    sent.pop("sending")
                    self._save_sent(target, sid, sent)
                self._forget_records(target)
                raise
        self._forget_records(target)
        given = _RECORD_ID_RE.search(reply)
        if given:
            sent["record"] = given.group(1)
        return bool(_WAS_THERE_RE.search(reply))

    @staticmethod
    def _record_of(
        records: List[Dict[str, Any]], sid: str
    ) -> Optional[Dict[str, Any]]:
        return next((r for r in records if any(
            isinstance(link, dict) and link.get("id") == _record_id(sid)
            for link in r.get("links") or [])), None)

    def _record_with_id(
        self, hub_url: str, token: str, target: "_Target", sid: str,
    ) -> Optional[Dict[str, Any]]:
        listed = _parse_records(*self._call_mcp_tool_raw(
            hub_url, token, "use_tool",
            {"name": "list_sessions", "arguments": {
                "workspace_id": target.workspace_id,
                "project_id": target.project_id,
                "external_id": _record_id(sid), "detail": "full"}},
            scope=target.scope))
        # A hub that did not know the filter would list others.
        return next((r for r in (listed[0] if listed else [])
                     if r.get("externalId") == _record_id(sid)), None)

    def _records(
        self, hub_url: str, token: str, target: "_Target"
    ) -> Optional[List[Dict[str, Any]]]:
        """All meeting records of a hub project. None when they cannot be
        read to the end: one that is missing may be further on. Kept for a
        minute: sending all past meetings asks for each of them."""
        key = (hub_url, target.workspace_id, target.project_id)
        with self._ctx_lock:
            kept = self._records_cache.get(key)
        if kept and time.monotonic() - kept[0] < _RECORDS_CACHE_TTL_S:
            return kept[1]
        wanted: Dict[str, Any] = {
            "workspace_id": target.workspace_id,
            "project_id": target.project_id,
            "kind": "meeting", "limit": _LISTED, "detail": "full"}
        records: List[Dict[str, Any]] = []
        cursors: Set[str] = set()
        while len(cursors) < _MAX_LISTS:
            try:
                listed = _parse_records(*self._call_mcp_tool_raw(
                    hub_url, token, "use_tool",
                    {"name": "list_sessions", "arguments": wanted},
                    scope=target.scope))
            except HubPermanent:
                if not cursors:
                    raise
                return None
            if listed is None:
                return None
            records += listed[0]
            cursor = listed[1]
            if not cursor:
                with self._ctx_lock:
                    self._records_cache[key] = (time.monotonic(), records)
                return records
            if cursor in cursors:
                break
            cursors.add(cursor)
            wanted = {**wanted, "cursor": cursor}
        return None

    def _forget_records(self, target: "_Target") -> None:
        with self._ctx_lock:
            for key in [k for k in self._records_cache
                        if k[1:] == (target.workspace_id, target.project_id)]:
                del self._records_cache[key]

    def _note_sending(self, target: "_Target", sid: str,
                      args: Dict[str, Any], sent: Sent) -> None:
        sent["sending"] = _args_mark(args)
        self._save_sent(target, sid, sent)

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
        hub_url = self._hub_address(binding)
        if _base_url_error(hub_url):
            return ""
        token = self._token(scope, binding)
        if not token:
            return ""

        cache_key = _context_key(scope, client_key)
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
            if isinstance(e, HubPermanent) and scope == CONNECTION_KEY:
                # A project deleted on the hub is looked up by name again.
                client = (client_key or "").strip().lower()
                if self._project_is_gone(_Target(
                        scope, binding, client, ws_id, proj_id, False), e,
                        timeout_s=_PULL_TIMEOUT_S):
                    self._forget_client_project(client)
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
