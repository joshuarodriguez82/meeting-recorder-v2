"""
Which session files are only the stub of a recording that never was.

A session file is written when a recording starts. If the app dies before
there is any audio, that file stays behind with nothing in it, and it is
cleared: from Settings on request, and at startup once it is old.

A finished meeting looks the same by its audio alone. The audio clean-up
removes the sound after some days and keeps the transcript and summary,
and deciding by the missing sound deleted those too. Field data
2026-12-16: meetings of 30 minutes to 4 hours, recorded and transcribed
in full, went as stubs a month later.
"""

from __future__ import annotations

from pathlib import Path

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


def is_stub(data: dict, json_path: Path) -> bool:
    """Whether ``data``, read from ``json_path``, is a session with no
    audio and nothing in it. In doubt the answer is no: a stub that stays
    is a row in a list, a meeting that goes is gone."""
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
    # The path is the one on the machine that recorded it. In a synced
    # folder the sound can be right here under this machine's own path.
    return not (Path(audio_path).exists()
                or json_path.with_suffix(".wav").exists())


def expected_here(audio_path: str, recordings_dir: str) -> bool:
    """Whether this machine is the one to miss that audio: another one
    sharing the folder may have it."""
    return Path(audio_path).parent == Path(recordings_dir)
