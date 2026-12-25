"""
Which session files are only the stub of a recording that never was, and
clearing those.

A session file is written when a recording starts. If the app dies before
there is any audio, that file stays behind with nothing in it, and it is
cleared: from Settings on request, and at startup once it is old.

A finished meeting looks the same by its audio alone. The audio clean-up
removes the sound after some days and keeps the transcript and summary,
and deciding by the missing sound deleted those too. Field data
2026-12-16: meetings of 30 minutes to 4 hours, recorded and transcribed
in full, went as stubs a month later.

In doubt the answer is no: a stub that stays is a row in a list, a
meeting that goes is gone.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

from services.recovery_service import _local_capture_dir

# What a session has without anything having been recorded or written: who
# and when, and how the attempt went. Anything else with a value in it, a
# field added later included, is content. So is a measured audio length:
# there was a recording, wherever its sound is now.
_NOT_CONTENT = frozenset({
    "session_id", "display_name", "started_at", "ended_at", "audio_path",
    "template", "client", "project", "client_source",
    "client_source_detail", "attendees", "organizer",
    "audio_integrity_warning", "audio_expected_duration_s",
    "processing_error",
    "auto_process_pending", "sync_warning", "capture_warning",
    "finalize_duration_s", "aec_outcome", "finalize_status",
    "finalize_aec_requested", "finalize_started_at", "finalize_error",
})


def is_stub(data: object, json_path: Path) -> bool:
    """Whether ``data``, read from ``json_path``, is a session with no
    audio and nothing in it, left by this computer."""
    if not isinstance(data, dict):
        return False
    audio_path = data.get("audio_path")
    if not audio_path or not isinstance(audio_path, str):
        return False
    if any(value for key, value in data.items() if key not in _NOT_CONTENT):
        return False
    # A sync client names its conflict copies after the original
    # ("session_AAAA1111-LAPTOP.json"), and the id inside is still the
    # original's: clearing the copy deleted the original.
    own_id = json_path.stem.removeprefix("session_")
    if (data.get("session_id") or own_id) != own_id:
        return False
    # Recorded into another folder: on another computer that shares this
    # one and may have the audio still to sync, or here before the folder
    # was moved.
    if Path(audio_path).parent != json_path.parent:
        return False
    return not (Path(audio_path).exists()
                or _has_raw_audio(own_id, json_path.parent)
                or any(_is_content(p) for p in _beside(json_path)))


def clear(json_path: Path) -> bool:
    """Delete the stub at ``json_path`` with its log. False, and nothing
    deleted, when it is not a stub now: between listing it and this, its
    recording can have been recovered or synced."""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return False
    if not is_stub(data, json_path):
        return False
    for path in _beside(json_path):
        path.unlink(missing_ok=True)
    json_path.unlink(missing_ok=True)
    return True


def _beside(json_path: Path) -> list[Path]:
    """The other files of the session: ``session_<id>.<anything>``."""
    pattern = glob.escape(json_path.stem) + ".*"
    return [p for p in json_path.parent.glob(pattern) if p != json_path]


def _is_content(path: Path) -> bool:
    """Whether a file beside a session holds anything. Only its log and
    an empty list or object do not."""
    if path.suffix == ".log":
        return False
    if path.suffix != ".json":
        return True
    try:
        return bool(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, RecursionError):
        return True


def _has_raw_audio(session_id: str, recordings_dir: Path) -> bool:
    """Whether the recording as captured is still there: it is running,
    or waiting to be recovered, which can have failed so far."""
    pattern = f"_*_{glob.escape(session_id)}*.wav"
    return any(True for folder in (_local_capture_dir(), recordings_dir)
               for _ in folder.glob(pattern))
