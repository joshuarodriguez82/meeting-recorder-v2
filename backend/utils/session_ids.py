"""
What a session id may look like.

Ids are eight hex digits this app makes, but they come back in as text:
in a URL, and in session files, which other machines write into a synced
folder. File names are built from them, and on delete they are searched
for with a glob. ``*`` would match every session there, and
``..\\..\\x`` leaves the folder.
"""

import re

_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def is_session_id(value: object) -> bool:
    return isinstance(value, str) and bool(_SESSION_ID.fullmatch(value))


def checked_session_id(value: object) -> str:
    """``value``, or ValueError when no session can have this id."""
    if not is_session_id(value):
        raise ValueError(f"not a session id: {str(value)[:80]!r}")
    return value    # type: ignore[return-value]
