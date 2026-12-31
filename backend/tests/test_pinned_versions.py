"""The packages an install asks for and the versions it pins agree.

pip gets both files: requirements-*.txt with -r and constraints-*.txt with
-c. A pin outside its requirement makes every new install fail.
"""

import json
from pathlib import Path

import pytest

packaging = pytest.importorskip("packaging")
from packaging.requirements import Requirement  # noqa: E402
from packaging.utils import canonicalize_name  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
MACHINES = {
    "cpu": {"sys_platform": "win32", "platform_machine": "AMD64"},
    "mac": {"sys_platform": "darwin", "platform_machine": "arm64"},
}


def _lines(name):
    for line in (BACKEND / name).read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith(("#", "-")):
            yield line


def _wanted(label, name=None):
    env = {**MACHINES[label], "python_version": "3.12"}
    found = [Requirement(line)
             for line in _lines(name or f"requirements-{label}.txt")]
    return {canonicalize_name(r.name): r for r in found
            if r.marker is None or r.marker.evaluate(env)}


def _pinned(label):
    pins = (line.partition("==") for line in _lines(f"constraints-{label}.txt"))
    return {canonicalize_name(name): version for name, _, version in pins if version}


@pytest.mark.parametrize("label", MACHINES)
def test_each_pin_is_one_the_requirement_allows(label):
    pins = _pinned(label)
    # An exact requirement needs no pin of its own.
    wrong = {name: (str(req.specifier), pins.get(name))
             for name, req in _wanted(label).items()
             if not (str(req.specifier).startswith("==") if name not in pins
                     else req.specifier.contains(pins[name], prereleases=True))}
    assert wrong == {}


@pytest.mark.parametrize("label", MACHINES)
@pytest.mark.parametrize("version, why", [
    ("18.1.0", "withdrawn: memory corruption while decoding"),
    ("19.1.0", "faster-whisper 1.2.1 passes av.open() an argument it dropped"),
])
def test_a_refresh_can_not_pick_a_decoder_that_breaks(label, version, why):
    # requirements.txt is what a repair uses when the other one is missing.
    for name in (f"requirements-{label}.txt", "requirements.txt"):
        assert not _wanted(label, name)["av"].specifier.contains(version), why


def test_the_app_asks_for_the_macos_its_packages_need():
    """av 18 and onnxruntime 1.29 have Apple Silicon wheels for macOS 14 and
    later only, so a new install can't be built on anything older."""
    conf = json.loads((BACKEND.parent / "src-tauri" / "tauri.conf.json")
                      .read_text(encoding="utf-8"))
    assert conf["bundle"]["macOS"]["minimumSystemVersion"] == "14.0"
    for name in ("README.md", "MAC_SETUP.md"):
        text = (BACKEND.parent / name).read_text(encoding="utf-8")
        assert "macOS 14" in text, name
