"""
Whether a path that came out of a file lies in one of the app's folders.

Session files, client settings and the like are synced between machines,
so a path in one is not trusted: it can be damaged, written by something
else, or right on another machine only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional

_WINDOWS = os.name == "nt"


def on_unknown_host(raw: object, folders: Iterable[Path]) -> bool:
    """Whether ``raw`` is a Windows network path (``\\\\host\\share``) to
    a place none of ``folders`` is in. Only to look whether such a file is
    there, Windows signs in to that host as the user, so this goes by the
    text and has to come first."""
    if not _WINDOWS:
        return False

    def plain(path: object) -> str:
        return str(path).replace("/", "\\").lower()
    path = plain(raw)
    return path.startswith("\\\\") and not any(
        path.startswith(plain(folder).rstrip("\\") + "\\")
        for folder in folders)


def resolve_within(raw: object, folders: Iterable[Path]) -> Optional[Path]:
    """``raw`` as an absolute path without links, if it is in one of
    ``folders`` or is one of them. None otherwise, and for anything that
    is not a path."""
    if not raw or not isinstance(raw, (str, Path)):
        return None
    folders = list(folders)
    if on_unknown_host(raw, folders):
        return None
    try:
        path = Path(raw).expanduser().resolve()
        if any(path.is_relative_to(folder) for folder in folders):
            return path
        # On macOS and Windows a folder typed in other letter case is the
        # same folder, and only the file system knows it.
        known = {_identity(folder) for folder in folders} - {None}
        if known and any(_identity(p) in known for p in (path, *path.parents)):
            return path
    except (OSError, ValueError, RuntimeError):
        # A NUL, a loop of links, the home of a user who does not exist.
        pass
    return None


def _identity(path: Path) -> Optional[tuple[int, int]]:
    try:
        st = path.stat()
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino) if st.st_ino else None
