"""setup.py installs what the installed app installs.

It had a package list of its own, which fell behind: a backend built from
source had no keychain, no document indexing and no system audio on a Mac.
"""

import importlib.util
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def setup_script():
    spec = importlib.util.spec_from_file_location("setup_script", ROOT / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("windows,only_here", [
    (True, "pyaudiowpatch"), (False, "pyobjc-framework-ScreenCaptureKit")])
def test_setup_installs_the_requirements_of_the_app(setup_script, windows, only_here):
    names = {Requirement(r).name
             for r in setup_script.backend_requirements(windows=windows)}
    assert {"fastapi", "keyring", "pypdf", "python-docx", only_here} <= names
    assert not names & {"torch", "torchaudio"}, "these depend on the GPU"
