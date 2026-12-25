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
import time
from pathlib import Path
from typing import Union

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
