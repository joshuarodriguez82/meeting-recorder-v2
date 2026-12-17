"""
The test suite must never read or write the installed app's files.

conftest moves the system temp dir, the log dir and the event log into a
per-run sandbox before any app module is imported. These checks pin that
every path the app resolves at runtime lands inside it: the capture dir
(where a live recording's temps sit, and which the startup recovery
sweep scans), backend.log, crash.log and events.jsonl. If one of them
escapes, a test that boots the server can again reach a recording the
real app is making, and test events land in the app's own diagnostics.
"""

import os
import subprocess  # nosec B404 - fixed argv, runs this interpreter only
import sys
import tempfile
from pathlib import Path

import conftest


def _inside(path: Path, root: Path) -> bool:
    return Path(path).resolve().is_relative_to(Path(root).resolve())


def test_capture_dirs_are_in_the_sandbox():
    """recording_service, recovery_service and audio_utils each build the
    capture dir as <tempfile.gettempdir()>/meeting_recorder_capture.
    recording_service itself is not imported here: it pulls in
    config.settings, whose python-dotenv the minimal CI venv lacks."""
    from services import recovery_service

    for capture_dir in (
        recovery_service._local_capture_dir(),
        Path(tempfile.gettempdir()) / "meeting_recorder_capture",
    ):
        assert _inside(capture_dir, conftest.SUITE_TEMP), capture_dir


def test_log_and_event_paths_are_in_the_sandbox():
    from utils import crash_log, events
    from utils import logger as app_logger

    assert _inside(app_logger.default_log_dir(), conftest.SUITE_LOG_DIR)
    assert _inside(app_logger.backend_log_path(), conftest.SUITE_LOG_DIR)
    assert _inside(crash_log.crash_log_path(), conftest.SUITE_LOG_DIR)
    assert _inside(events.event_log_path(), conftest.SUITE_LOG_DIR)


def test_subprocesses_inherit_the_sandboxed_temp_dir():
    """finalize_audio.py runs as a subprocess; it must resolve the same
    sandboxed temp dir, not the machine's."""
    out = subprocess.run(  # nosec B603 - fixed argv, no shell, no external input
        [sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"],
        capture_output=True, text=True, check=True, env=os.environ.copy(),
    ).stdout.strip()
    assert _inside(Path(out), conftest.SUITE_TEMP), out
