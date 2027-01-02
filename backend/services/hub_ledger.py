"""
What each meeting has already sent to the Context Hub.

Sending is repeated all the time: "Send past meetings" goes over every
meeting, a meeting is processed again, a push is cut off half-way. Each
meeting therefore keeps a note of what it sent, beside it in the recordings
folder. Without it everything would go again each time; the hub knows a
repeat by its id, but not what was sent before 3.0.4, which had none:

    session_<id>.hub.json
    {"<workspace>/<project>": {"session": "...", "tasks": [...],
                               "memories": [...]}}

"memories" is what versions up to 2.92.2 saved of the decisions. None are
saved now; the entries are read and kept.

One file per meeting. In one list for all, only the newest 500 fitted:
from the 501st meeting on, each push dropped the note of the next one,
and sending past meetings a second time sent every one of them again.

By hub project, because a meeting moved to another client goes to another
project, which has none of it yet.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from utils.atomic_io import write_text_atomic
from utils.session_ids import checked_session_id

SUFFIX = ".hub.json"

Sent = Dict[str, Any]


def nothing_sent() -> Sent:
    return {"session": "", "tasks": [], "memories": []}


def as_sent(entry: Any) -> Optional[Sent]:
    """``entry`` as read from a file, or None when it is not one."""
    if not isinstance(entry, dict):
        return None

    def texts(key: str) -> List[str]:
        values = entry.get(key)
        return [str(v) for v in values] if isinstance(values, list) else []
    sent = {"session": str(entry.get("session") or ""),
            "tasks": texts("tasks"), "memories": texts("memories")}
    # The version the hub gave the record when it was last corrected.
    if isinstance(entry.get("version"), int):
        sent["version"] = entry["version"]
    # A mark of the record that was on its way when this was written.
    if entry.get("sending"):
        sent["sending"] = str(entry["sending"])
    # What the hub calls the record, for its tasks to point to.
    if entry.get("record"):
        sent["record"] = str(entry["record"])
    # Tasks that were on their way: what tells each one from others (title,
    # line naming the meeting, whole text where the title is cut).
    pending = entry.get("sending_tasks")
    if isinstance(pending, dict):
        pending = {
            str(fp): [str(v) for v in told] for fp, told in pending.items()
            if isinstance(told, list) and len(told) == 3}
        if pending:
            sent["sending_tasks"] = pending
    return sent


class HubLedger:
    def __init__(self, recordings_dir: Path) -> None:
        self._dir = Path(recordings_dir)

    def _path(self, session_id: str) -> Path:
        return self._dir / f"session_{checked_session_id(session_id)}{SUFFIX}"

    def _read(self, session_id: str) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(
                self._path(session_id).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return None
        return data if isinstance(data, dict) else None

    def sent(self, session_id: str, target: str) -> Optional[Sent]:
        """What the meeting has sent to ``target``. None when there is no
        readable note of the meeting at all."""
        data = self._read(session_id)
        if data is None:
            return None
        return as_sent(data.get(target)) or nothing_sent()

    def targets(self) -> Set[str]:
        """Every hub project that a meeting has sent something to."""
        found: Set[str] = set()
        for path in self._dir.glob(f"session_*{SUFFIX}"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError):
                continue
            if isinstance(data, dict):
                found.update(
                    target for target, entry in data.items()
                    if (as_sent(entry) or nothing_sent()) != nothing_sent())
        return found

    def save(self, session_id: str, target: str, sent: Sent) -> None:
        data = self._read(session_id) or {}
        if data.get(target) == sent:
            return
        data[target] = sent
        write_text_atomic(self._path(session_id),
                          json.dumps(data, ensure_ascii=False, indent=2))
