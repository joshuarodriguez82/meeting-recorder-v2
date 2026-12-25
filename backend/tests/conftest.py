"""
Shared fixtures for the backend test suite.

The backend is laid out as a flat package rooted at backend/ (server.py
does `from utils.logger import ...`), so the suite injects that root
onto sys.path — tests run from anywhere: `pytest backend/tests` at the
repo root, or `pytest tests` inside backend/.

Scope note: this suite deliberately covers ONLY the data-loss surface —
audio finalization, crash recovery, and session persistence. No FastAPI
endpoints, no ML models, no network. The only third-party deps are
numpy / scipy / soundfile, which install in seconds in CI.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import dotenv  # noqa: F401  before a test file puts a stand-in there for all
import numpy as np
import pytest
import soundfile as sf

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


# ---------------------------------------------------------------------------
# Keep the suite out of the installed app's files.
#
# The app's live capture temps sit in <system temp>/meeting_recorder_capture,
# and its backend.log / crash.log / events.jsonl in the per-user app data
# dir. A test that boots the server runs the startup crash-recovery sweep,
# and that sweep scans the capture dir: pointed at the real one, it can
# merge and unlink the mic temp of a recording the installed app is making
# at that moment (field repro 2026-12-16: a running recording lost its mic
# audio to a test-suite server boot, and the test processes' events landed
# in the app's own events.jsonl). So before any test module imports app
# code, the system temp dir, the log dir and the event log all move into a
# throwaway directory for this run. Environment variables carry it to the
# subprocesses tests spawn (finalize_audio.py). pytest's own tmp_path root
# stays where it was, so failure artifacts are kept as usual.
# ---------------------------------------------------------------------------
_REAL_TEMP = tempfile.gettempdir()
os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", _REAL_TEMP)
SUITE_SANDBOX = Path(tempfile.mkdtemp(prefix="meeting-recorder-tests-"))
SUITE_TEMP = SUITE_SANDBOX / "tmp"
SUITE_LOG_DIR = SUITE_SANDBOX / "logs"
SUITE_DATA_DIR = SUITE_SANDBOX / "data"
SUITE_TEMP.mkdir()
SUITE_LOG_DIR.mkdir()
SUITE_DATA_DIR.mkdir()
for _var in ("TMPDIR", "TEMP", "TMP"):
    os.environ[_var] = str(SUITE_TEMP)
tempfile.tempdir = str(SUITE_TEMP)
os.environ["MEETING_RECORDER_LOG_DIR"] = str(SUITE_LOG_DIR)
os.environ["MEETING_RECORDER_EVENT_LOG"] = str(SUITE_LOG_DIR / "events.jsonl")
os.environ["MEETING_RECORDER_DATA_DIR"] = str(SUITE_DATA_DIR)


def _cleanup_sandbox() -> None:
    import contextlib
    import logging
    with contextlib.suppress(Exception):
        from utils import crash_log
        crash_log.disable_crash_logging()
    with contextlib.suppress(Exception):
        logging.shutdown()
    shutil.rmtree(SUITE_SANDBOX, ignore_errors=True)


atexit.register(_cleanup_sandbox)


def write_sine_wav(
    path: Path,
    duration_s: float,
    samplerate: int,
    freq_hz: float = 440.0,
    amplitude: float = 0.5,
    channels: int = 1,
) -> Path:
    """Synthesize a sine-tone WAV — the test stand-in for captured audio."""
    t = np.arange(int(duration_s * samplerate)) / samplerate
    tone = (amplitude * np.sin(2 * np.pi * freq_hz * t)).astype(np.float32)
    if channels == 2:
        tone = np.column_stack([tone, tone])
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), tone, samplerate, subtype="FLOAT")
    return path


def write_silence_wav(path: Path, duration_s: float, samplerate: int) -> Path:
    frames = np.zeros(int(duration_s * samplerate), dtype=np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), frames, samplerate, subtype="FLOAT")
    return path


def rms(block: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0


@pytest.fixture
def recordings_dir(tmp_path: Path) -> Path:
    d = tmp_path / "recordings"
    d.mkdir()
    return d
