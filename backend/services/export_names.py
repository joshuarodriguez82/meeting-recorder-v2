"""Which meeting each exported file name belongs to.

An export is named after its meeting, and a call that is stopped and started
again from the same calendar entry gets the same name. Its transcript and
summary used to take the place of the first call's in the client's folder.

Here every meeting gets a name of its own in each folder and keeps it. The
first one gets the plain name, the others have their start time added. That
is written down, not worked out from the list of meetings each time: a
meeting can be missing from the list because the archive is offline, or
because it was deleted or moved to another client, and the next one would
then have taken its name and written over its files.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional, Union

from services.export_reconcile import expected_artifacts, field, stem_of
from utils.atomic_io import write_text_atomic
from utils.logger import get_logger

logger = get_logger(__name__)


def folder_key(folder: Union[str, Path]) -> str:
    """One spelling for a folder, however it was typed. In lower case, like
    the names: normcase does that on Windows only."""
    return os.path.normcase(
        os.path.normpath(os.path.expanduser(str(folder)))).casefold()


def _id(session) -> str:
    return str(field(session, "session_id", "session_id") or "")


def _started(session) -> str:
    """As text that sorts by time, the same for a loaded meeting as for a
    listed one. One without a start comes last."""
    at = field(session, "started_at", "started_at")
    return at.isoformat() if hasattr(at, "isoformat") else str(at or "~")


def _suffixes(session) -> Iterator[str]:
    """What may be added to this meeting's name, in order of preference."""
    yield ""
    at = re.search(r"T(\d\d):(\d\d):(\d\d)", _started(session))
    if at:
        yield f" {at[1]}{at[2]}"
        yield f" {at[1]}{at[2]}{at[3]}"
    yield f" {_id(session)}"


class ExportNames:
    """Kept in a file on this computer: {folder: {"names": {name: meeting
    id}, "unsure": [meeting id]}}. Names are in lower case, as two that
    differ in case are one file on most Macs and on Windows."""

    def __init__(self, path: Union[str, Path]):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._data: Optional[dict] = None

    def _folder(self, folder: str) -> dict:
        if self._data is None:
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = {}
            except (OSError, ValueError) as e:
                logger.warning(f"Export names can't be read, made anew: {e}")
                data = {}
            self._data = data if isinstance(data, dict) else {}
        entry = self._data.get(folder_key(folder))
        if not (isinstance(entry, dict)
                and isinstance(entry.get("names"), dict)
                and isinstance(entry.get("unsure"), list)):
            entry = self._data[folder_key(folder)] = {"names": {}, "unsure": []}
        return entry

    def _save(self) -> None:
        try:
            write_text_atomic(self._path, json.dumps(
                self._data, ensure_ascii=False, indent=1))
        except OSError as e:
            # They still hold until the app is closed.
            logger.warning(f"Export names can't be saved: {e}")

    @staticmethod
    def _known(names: Dict[str, str], session) -> Optional[str]:
        stem = stem_of(session)
        return next((s for s in _suffixes(session)
                     if names.get((stem + s).casefold()) == _id(session)), None)

    def known(self, folder: str, session) -> Optional[str]:
        """What is added to this meeting's name in ``folder``, or None if it
        has no name there yet."""
        with self._lock:
            return self._known(self._folder(folder)["names"], session)

    def assign(self, folder: str, sessions: Iterable) -> Dict[str, str]:
        """Give every one of ``sessions`` that has something to export a name
        in ``folder``, the earliest first. Returns {id: what is added}."""
        with self._lock:
            entry = self._folder(folder)
            names, unsure = entry["names"], entry["unsure"]
            out: Dict[str, str] = {}
            new = []
            for s in sorted((s for s in sessions if expected_artifacts(s)),
                            key=lambda s: (_started(s), _id(s))):
                suffix = self._known(names, s)
                if suffix is None:
                    new.append(s)
                else:
                    out[_id(s)] = suffix
            plain = {stem_of(s).casefold() for s in new}
            for s in new:
                stem = stem_of(s)
                for suffix in _suffixes(s):
                    name = (stem + suffix).casefold()
                    # Not one that another meeting is really called.
                    if name not in names and not (suffix and name in plain):
                        break
                names[name] = _id(s)
                out[_id(s)] = suffix
                if suffix:
                    # Until now they may have shared a file, so either one's
                    # text can be in it. Both are written once more.
                    for sid in (names.get(stem.casefold()), _id(s)):
                        if sid and sid not in unsure:
                            unsure.append(sid)
            if new:
                self._save()
            return out

    def unsure(self, folder: str, session_id: str) -> bool:
        """Whether what is under this meeting's name may be another's."""
        with self._lock:
            return session_id in self._folder(folder)["unsure"]

    def written(self, folder: str, session_id: str) -> None:
        """This meeting's files were written under its own name."""
        with self._lock:
            unsure = self._folder(folder)["unsure"]
            if session_id in unsure:
                unsure.remove(session_id)
                self._save()
