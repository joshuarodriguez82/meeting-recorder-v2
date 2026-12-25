"""Put a finished file in place in one step.

A reader, or a crash, must see either the old file or the whole new one,
never half of it. ``os.replace`` gives that on every platform, with one
practical catch on Windows: a cloud-sync client (OneDrive, Google Drive)
or a virus scanner that has the target open for a moment makes the
rename fail with a sharing violation. That lock clears in well under a
second, so the rename is retried briefly before it is reported.
"""

from __future__ import annotations

import errno
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Union

#: Errors that mean "somebody has the file open right now".
_BUSY_ERRNOS = {errno.EACCES, errno.EBUSY, errno.EPERM}

#: Waits between attempts, in seconds: about 3 s in total.
_REPLACE_DELAYS_S = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5)


def replace_with_retry(src: Union[str, Path], dst: Union[str, Path]) -> None:
    """``os.replace(src, dst)``, waiting out a short lock on ``dst``.

    Raises the last error when the lock does not clear, and any other
    error at once. ``src`` is left where it is on failure."""
    for delay in _REPLACE_DELAYS_S:
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            if e.errno not in _BUSY_ERRNOS:
                raise
        time.sleep(delay)
    os.replace(src, dst)


def write_text_atomic(path: Union[str, Path], text: str) -> None:
    """Write a UTF-8 text file in one step."""
    def _write(tmp: Path) -> None:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    _in_one_step(Path(path), _write)


def copy_atomic(src: Union[str, Path], dst: Union[str, Path]) -> None:
    """``shutil.copy2(src, dst)`` in one step."""
    _in_one_step(Path(dst), lambda tmp: shutil.copy2(src, tmp))


def _in_one_step(path: Path, produce: Callable[[Path], object]) -> None:
    # Beside the target: a rename is only one step within a file system.
    # Hidden, and not named like the target, so nothing that lists the
    # folder picks up a file that is still being written.
    tmp = path.with_name(
        f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        produce(tmp)
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass    # never created, or already in place
        raise
