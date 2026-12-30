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
import ipaddress
import os
import shutil
import socket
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
# Never let a test repair the environment it runs in.
#
# server.py checks its speech libraries at import and, when one is
# missing, shells out to pip to install the app's requirements. That is
# right for the packaged app and wrong for a test run: the test
# environment has none of them by design, so one `import server` without
# the opt-out installs torch, pyannote and several gigabytes more into
# whatever environment pytest is using, and blocks for minutes while it
# does (repro 2026-12-18: test_portal_push.py run on its own).
# tests/_app_import.py sets the opt-out, but only for tests that import
# the app through it; a test that imports server directly was safe only
# when another test had imported it first. Set here, it holds for every
# test, in any order, run alone or as part of the suite.
# ---------------------------------------------------------------------------
os.environ["MEETING_RECORDER_SKIP_DEP_REPAIR"] = "1"


# ---------------------------------------------------------------------------
# No outbound network.
#
# The suite is meant to be hermetic, and one route made it not so:
# GET /models/free fetches a public model catalogue, and the every-GET
# sweep calls every parameterless GET, so each run sent a real request.
# A handler added tomorrow that calls a provider would do the same, with
# whatever API key the machine has configured.
#
# So name resolution and connect() are limited to this machine. A
# blocked attempt raises an OSError, which is what an offline machine
# produces, so a handler takes the same path it takes for a user with no
# network. Each attempt is recorded in BLOCKED_OUTBOUND and listed at
# the end of the run, so a new one is visible rather than silent.
#
# Proxy settings are cleared as well: a local proxy is a loopback
# address, so a request routed through one would pass the address check
# and still leave the machine.
# ---------------------------------------------------------------------------
class OutboundNetworkBlocked(ConnectionRefusedError):
    """A test tried to reach something other than this machine."""


#: One {"host", "via", "test"} entry per blocked attempt, in order.
BLOCKED_OUTBOUND: list = []

_LOCAL_NAMES = frozenset({"", "localhost", "localhost.localdomain",
                          "ip6-localhost", "ip6-loopback"})

for _var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
             "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_var, None)


def _is_this_machine(host) -> bool:
    if host is None:
        return True  # getaddrinfo(None, port): the wildcard / loopback
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    name = str(host).strip().strip("[]").split("%", 1)[0].lower()
    if name in _LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_unspecified


def _refuse(host, via: str):
    BLOCKED_OUTBOUND.append({
        "host": str(host), "via": via,
        "test": os.environ.get("PYTEST_CURRENT_TEST", ""),
    })
    return (f"outbound network is blocked in the backend test suite "
            f"({via} {host}); see tests/conftest.py")


_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _is_ip_literal(host) -> bool:
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    try:
        ipaddress.ip_address(str(host).strip("[]").split("%", 1)[0])
    except ValueError:
        return False
    return True


def _guarded_getaddrinfo(host, *args, **kwargs):
    # An IP literal needs no lookup, so nothing leaves the machine here;
    # connect() is where it is refused, with the error a refused
    # connection really produces.
    if not _is_this_machine(host) and not _is_ip_literal(host):
        raise socket.gaierror(socket.EAI_NONAME, _refuse(host, "lookup of"))
    return _real_getaddrinfo(host, *args, **kwargs)


def _checked_address(sock, address):
    """Only IP sockets carry a host; a Unix socket path is local."""
    if (sock.family in (socket.AF_INET, socket.AF_INET6)
            and isinstance(address, tuple) and address
            and not _is_this_machine(address[0])):
        raise OutboundNetworkBlocked(_refuse(address[0], "connect to"))


def _guarded_connect(self, address):
    _checked_address(self, address)
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    _checked_address(self, address)
    return _real_connect_ex(self, address)


socket.getaddrinfo = _guarded_getaddrinfo
socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex


#: Blocked attempts that are expected on every run, with the reason.
#: Anything else is listed at the end of the run.
EXPECTED_BLOCKED = {
    # GET /models/free asks a public catalogue for its free models; the
    # every-GET sweep calls it, and with the fetch refused the handler
    # answers with an empty list, as it does for a user who is offline.
    "openrouter.ai": "GET /models/free, exercised by the every-GET sweep",
}


def unexpected_blocked() -> dict:
    """host -> sorted test ids, for attempts nobody has accounted for.

    The guard's own tests provoke refusals on purpose and are left out.
    """
    hosts: dict = {}
    for entry in BLOCKED_OUTBOUND:
        test = entry["test"].split(" ")[0]
        if "test_suite_network.py" in test or entry["host"] in EXPECTED_BLOCKED:
            continue
        hosts.setdefault(entry["host"], set()).add(test)
    return {h: sorted(t for t in tests if t) for h, tests in hosts.items()}


def pytest_terminal_summary(terminalreporter):
    hosts = unexpected_blocked()
    if not hosts:
        return
    terminalreporter.section("outbound network attempts (blocked)")
    terminalreporter.write_line(
        "A test tried to reach another machine. Stub the call, or add the "
        "host to EXPECTED_BLOCKED in tests/conftest.py with the reason.")
    for host in sorted(hosts):
        tests = hosts[host]
        terminalreporter.write_line(
            f"{host}: {len(tests)} test(s), first: "
            f"{tests[0] if tests else 'outside a test'}")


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
