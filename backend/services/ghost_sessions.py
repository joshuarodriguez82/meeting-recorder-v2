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

import json
from collections import defaultdict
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


class Files:
    """What is in the recordings folder and the folder for running
    recordings, each listed once: a synced folder can take a while to
    list, and there can be a stub for every failed start of months."""

    def __init__(self, recordings_dir: Path):
        self.of_session: dict[str, list[Path]] = defaultdict(list)
        self._raw: list[str] = []
        for path in recordings_dir.iterdir():
            self.of_session[path.name.partition(".")[0]].append(path)
            self._add_raw(path)
        capture_dir = _local_capture_dir()
        if capture_dir != recordings_dir and capture_dir.is_dir():
            for path in capture_dir.iterdir():
                self._add_raw(path)

    def _add_raw(self, path: Path) -> None:
        if path.name.startswith("_") and path.suffix == ".wav":
            self._raw.append(path.name)

    def has_raw_audio(self, session_id: str) -> bool:
        """Whether the recording as captured is still there: it is
        running, or waiting to be recovered, which can have failed so
        far. ``_recording_<id>.wav`` and others like it."""
        return any(f"_{session_id}." in name for name in self._raw)


def is_stub(data: object, json_path: Path, files: Files) -> bool:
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
    # This computer records WAV. Anything else came from a phone, which has
    # made the recording before it writes the session file.
    if Path(audio_path).suffix.lower() != ".wav":
        return False
    # Recorded into another folder: on another computer that shares this
    # one and may have the audio still to sync, or here before the folder
    # was moved.
    if Path(audio_path).parent != json_path.parent:
        return False
    return not (Path(audio_path).exists()
                or files.has_raw_audio(own_id)
                or any(_is_content(p) for p in files.of_session[json_path.stem]
                       if p != json_path))


def clear(json_path: Path) -> bool:
    """Delete the stub at ``json_path`` with its log. False, and nothing
    deleted, when it is not a stub now: between listing it and this, its
    recording can have been recovered or synced."""
    try:
        files = Files(json_path.parent)
        data = json.loads(json_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return False
    if not is_stub(data, json_path, files):
        return False
    # Only what was just looked at. A recording that arrives now stays.
    for path in files.of_session[json_path.stem]:
        if path != json_path:
            path.unlink(missing_ok=True)
    json_path.unlink(missing_ok=True)
    return True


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
