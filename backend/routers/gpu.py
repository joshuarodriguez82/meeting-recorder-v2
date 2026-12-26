"""GPU status and CUDA runtime install routes (/gpu/*)."""

import asyncio
import os
import subprocess  # nosec B404 - fixed-argv pip invocation only
import sys
import threading
from fastapi import HTTPException
from pydantic import BaseModel

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/gpu/status")
async def gpu_status():
    _current_gpu_backend = srv()._current_gpu_backend
    _detect_gpu_hardware = srv()._detect_gpu_hardware
    _gpu_task_state = srv()._gpu_task_state
    def _status():
        return {
            "current": _current_gpu_backend(),
            "detected": _detect_gpu_hardware(),
            "task": dict(_gpu_task_state),
            "python_exe": sys.executable,
        }
    return await asyncio.to_thread(_status)


class GpuInstallRequest(BaseModel):
    backend: str  # "cpu" | "cuda" | "directml"


@routes.post("/gpu/install")
async def gpu_install(req: GpuInstallRequest):
    _gpu_task_state = srv()._gpu_task_state
    _run_pip_install = srv()._run_pip_install
    _lock = srv()._GPU_TASK_LOCK
    if _gpu_task_state["running"]:
        raise HTTPException(status_code=409, detail="A GPU install is already running")

    backend_id = req.backend.lower().strip()
    if backend_id == "cpu":
        args = [
            "--index-url", "https://download.pytorch.org/whl/cpu",
            "--force-reinstall", "--no-deps",
            "torch==2.6.0", "torchaudio==2.6.0",
        ]
        # Also remove torch-directml if present
        post = ["uninstall", "-y", "torch-directml"]
    elif backend_id == "cuda":
        # Apple dropped NVIDIA driver support in 2018 and PyTorch ships
        # zero CUDA wheels for macOS. If we let pip run it would churn for
        # ~30s and fail with "no matching distribution" — confusing the
        # user. Reject up front with the right answer instead.
        if sys.platform == "darwin":
            raise HTTPException(
                status_code=400,
                detail=(
                    "CUDA isn't available on macOS. NVIDIA drivers haven't "
                    "shipped on Mac since 2018, and PyTorch publishes no "
                    "CUDA wheels for macOS. On Apple Silicon, MPS (Metal "
                    "Performance Shaders) is already active by default — "
                    "no install needed. On Intel Macs, stay on CPU."
                ),
            )
        args = [
            # cu124 is the 12.x flavor PyTorch ships for torch 2.6.0;
            # cu121 was dropped from the index for this release. Bumped
            # from torch 2.2.2 because PyTorch only added Python 3.13
            # wheels starting at torch 2.5.0, and our bundled runtime
            # is Python 3.13.
            "--index-url", "https://download.pytorch.org/whl/cu124",
            "--force-reinstall", "--no-deps",
            "torch==2.6.0", "torchaudio==2.6.0",
        ]
        post = ["uninstall", "-y", "torch-directml"]
    elif backend_id == "directml":
        # DirectML is disabled at the API level until torch-directml ships
        # wheels for Python 3.13. Reject with a clear explanation instead of
        # letting pip fail with a cryptic "no matching distribution" error.
        raise HTTPException(
            status_code=400,
            detail=(
                "DirectML isn't available on this build yet. torch-directml "
                "only publishes wheels for Python 3.10; the app runs on "
                "Python 3.13. Stay on CPU — on non-NVIDIA laptops the "
                "speed difference isn't large. This will re-enable when "
                "Microsoft releases a newer torch-directml wheel."
            ),
        )
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown backend '{req.backend}'. Use cpu or cuda.",
        )

    # Said here and not in the thread: two clicks in a row both found
    # nothing running, and two installs wrote to the same packages.
    with _lock:
        if _gpu_task_state["running"]:
            raise HTTPException(status_code=409, detail="A GPU install is already running")
        _gpu_task_state["running"] = True

    def _do():
        try:
            _run_pip_install(args)
            if post and _gpu_task_state["phase"] == "complete":
                # Not complete yet: the screen says to restart the app then.
                done = _gpu_task_state["message"]
                _gpu_task_state.update(
                    phase="installing", message="Finishing up...")
                try:
                    subprocess.run(  # nosec B603 - fixed argv: this interpreter + pip; no shell, no user input
                        [sys.executable, "-m", "pip", *post],
                        capture_output=True, timeout=60,
                        creationflags=0x08000000 if os.name == "nt" else 0,
                    )
                finally:
                    _gpu_task_state.update(phase="complete", message=done)
        except Exception:  # nosec B110 - best-effort post-install step; failure must not crash the worker thread
            pass
        finally:
            # Only now: both steps change the same packages.
            _gpu_task_state["running"] = False
    threading.Thread(target=_do, daemon=True).start()
    return {"ok": True, "backend": backend_id}
