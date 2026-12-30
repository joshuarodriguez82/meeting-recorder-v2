"""
Retention / cleanup service.

Deletes WAV audio files based on age:
  - Processed recordings (has transcript): delete after N days
  - Unprocessed recordings (no transcript): delete after M days
  - Orphaned temp files (_recording_*.wav, _loopback_*.wav) > 1 day old

Session JSON files are NEVER deleted — only the audio is removed.
Transcripts, summaries, action items, decisions all live in the JSON
and remain searchable forever.
"""

import datetime
import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from utils.logger import get_logger
from utils.paths import on_unknown_host, resolve_within

logger = get_logger(__name__)

# Audio extensions the recorder ever writes as a client-folder copy.
_AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".flac")

# Recognises a recorder-created audio file by name when its session is
# gone (orphan). Two strong signals, both low false-positive:
#   - "session_<hex>"           → ExportService._base_name with no
#                                  display name
#   - "… - YYYY-MM-DD"          → the app's session-naming convention;
#                                  the trailing date also gives us the
#                                  file's age without a session record
_ORPHAN_NAME_RE = re.compile(
    r"(?:^session_[0-9a-fA-F]{4,}$)|(?:.+ - (\d{4}-\d{2}-\d{2})$)")


def folder_stats(recordings_dir: str) -> Dict[str, int]:
    """{total_bytes, session_count, wav_count} for everything retention
    manages — the main recordings folder PLUS the audio copies it placed
    in clients' Designated Folders. Counting only the main folder made
    the figure understate real usage and hid the effect of cleaning the
    client-folder copies."""
    path = Path(recordings_dir)
    if not path.exists():
        return {"total_bytes": 0, "session_count": 0, "wav_count": 0}
    total = 0
    wav_count = 0
    session_count = 0
    counted: set[str] = set()
    for p in path.iterdir():
        try:
            if p.is_file():
                counted.add(str(p.resolve()))
                total += p.stat().st_size
                if p.suffix.lower() == ".wav":
                    wav_count += 1
                # Not session_<id>.commitments.json and the like.
                if (p.name.startswith("session_") and p.suffix == ".json"
                        and "." not in p.stem):
                    session_count += 1
        except OSError:
            continue

    # Add the client-folder audio copies recorded on each session.
    for json_path in path.glob("session_*.json"):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        for extra in _exported(data):
            try:
                ep = Path(extra)
                if not ep.is_file():
                    continue
                rp = str(ep.resolve())
                if rp in counted:
                    continue
                counted.add(rp)
                total += ep.stat().st_size
                if ep.suffix.lower() == ".wav":
                    wav_count += 1
            except (OSError, TypeError, ValueError):
                continue

    return {
        "total_bytes": total,
        "session_count": session_count,
        "wav_count": wav_count,
    }


def format_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _is_processed(session_data: dict) -> bool:
    """A session is 'processed' if it has a transcript (segments)."""
    return bool(session_data.get("segments"))


def _base_name(data: dict) -> str:
    """Recreate ExportService._base_name from a session JSON so we can
    recognise the recorder's own audio copies sitting in a client's
    Designated Folder. MUST stay in sync with
    services/export_service.py:_base_name."""
    display = str(data.get("display_name") or "").strip()
    if display:
        safe = "".join(
            c if c.isalnum() or c in " -_" else "" for c in display
        ).strip()
        return safe or str(data.get("session_id") or "")
    return f"session_{data.get('session_id') or ''}"


def _exported(data: dict) -> List[str]:
    """The copies of its audio that a session file names."""
    copies = data.get("exported_audio_paths")
    return ([c for c in copies if isinstance(c, str) and c]
            if isinstance(copies, list) else [])


def _own_audio(
    path: Path, session_id: str, export_name: str,
    recordings_dir: Path, client_folders: List[Path],
) -> bool:
    """Whether ``path``, as named by that session's file, may be deleted.

    Session files are synced between machines, so one can be damaged,
    out of date or not written by this app, and whatever it names was
    deleted. Only audio counts, and only in the recordings folder. In a
    client's Designated Folder, which is named in a synced file as well,
    it has to be called what this meeting's export is called; elsewhere,
    such as in a recordings folder used earlier, what the recorder calls
    it. Another session's recording is never this one's to delete: that
    meeting may not have been transcribed yet."""
    if path.suffix.lower() not in _AUDIO_EXTS:
        return False
    recorded = re.fullmatch(
        r"(?:session|_recording|_loopback)_([0-9a-fA-F]{4,})", path.stem)
    if recorded:
        return recorded[1].lower() == session_id.lower()
    return (resolve_within(path, [recordings_dir]) is not None
            or (path.stem == export_name
                and resolve_within(path, client_folders) is not None))


def _read_session(json_path: Path) -> Optional[dict]:
    """What a session file holds, or None if it can't be read now.

    Nothing for a sidecar: the glob `session_*.json` also matches those,
    such as session_<id>.commitments.json, which holds a list."""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"Retention: could not read {json_path.name}: {e}")
        return None
    return data if isinstance(data, dict) else {}


def _days_since(data: dict, now: datetime.datetime) -> Optional[float]:
    """Days since the meeting started, or None if it doesn't say when."""
    try:
        started = datetime.datetime.fromisoformat(data.get("started_at") or "")
    except (TypeError, ValueError):
        return None
    return (now - started.replace(tzinfo=None)).total_seconds() / 86400


class _Copies:
    """The copies in clients' folders, by file name, with every meeting
    that may have written each.

    A copy is named after its meeting, so meetings with the same name share
    one file, and it holds the audio of the last one exported. Judged by
    the oldest of them, that audio was deleted days after it was made."""

    def __init__(self, sessions: Iterable[Optional[dict]], now: datetime.datetime,
                 processed_days: int, unprocessed_days: int):
        self._now = now
        self._after = {True: processed_days, False: unprocessed_days}
        self._names: set = set()
        # Lower case: two names that differ in case are one file on most
        # Macs and on Windows.
        self._meetings: Dict[str, List[tuple]] = {}
        # Meetings whose file can't be read now. One may have written any
        # copy, as recently as the copy itself is dated.
        self._unread: List[tuple] = []
        for data in sessions:
            if data is None:
                self._unread = [(True, None)]
                continue
            audio, copies = data.get("audio_path"), _exported(data)
            suffix = Path(audio).suffix.lower() if isinstance(audio, str) else ""
            name = _base_name(data) + (
                suffix if suffix in _AUDIO_EXTS else ".wav")
            if audio or copies:
                self._names.add(name)
            meeting = (_is_processed(data), _days_since(data, now))
            # The other computer's paths may be Windows ones.
            for key in {n.casefold() for n in (
                    name, *(re.split(r"[\\/]", c)[-1] for c in copies))}:
                self._meetings.setdefault(key, []).append(meeting)

    def knows(self, path: Path) -> bool:
        """Whether a meeting's copy is called this."""
        return path.name in self._names

    def due(self, path: Path) -> bool:
        """Whether it is past its days for every meeting it may belong to."""
        file_age = (self._now - datetime.datetime.fromtimestamp(
            path.stat().st_mtime)).total_seconds() / 86400
        return all(
            0 < self._after[processed] <= (file_age if age is None else age)
            for processed, age in self._unread + self._meetings.get(
                path.name.casefold(), []))

    def processed(self, path: Path) -> bool:
        return all(p for p, _ in self._meetings.get(path.name.casefold(), []))


def cleanup(
    recordings_dir: str,
    processed_days: int = 7,
    unprocessed_days: int = 30,
    dry_run: bool = False,
    client_export_dirs: Optional[List[str]] = None,
) -> Dict[str, int]:
    """
    Apply retention policy. Returns stats dict:
      {deleted_count, bytes_freed, processed_deleted, unprocessed_deleted,
       orphans_deleted}

    - processed_days <= 0  →  never delete processed audio
    - unprocessed_days <= 0 →  never delete unprocessed audio

    `client_export_dirs`: the configured per-client Designated Folders.
    Following only the `exported_audio_paths` recorded on a session
    misses copies an older app version made before that tracking
    existed (or whose session JSON was since deleted) — they orphan in
    the client folder forever. When these dirs are supplied we also
    sweep them directly, but ONLY delete files whose name exactly
    matches a recorder-generated export name (reconstructed from a
    session's display name) and that are older than the policy — never
    the user's own files that happen to live in that folder.
    """
    path = Path(recordings_dir)
    if not path.exists():
        return {"deleted_count": 0, "bytes_freed": 0,
                "processed_deleted": 0, "unprocessed_deleted": 0,
                "orphans_deleted": 0}

    now = datetime.datetime.now()
    deleted_count = 0
    bytes_freed = 0
    processed_deleted = 0
    unprocessed_deleted = 0
    orphans_deleted = 0
    counted: set = set()  # A trial run leaves them to be met again.
    own_folder = path.expanduser().resolve()
    client_folders = [Path(d).expanduser().resolve()
                      for d in client_export_dirs or [] if d]
    copies = _Copies(
        map(_read_session, path.glob("session_*.json")), now,
        processed_days, unprocessed_days)

    # 1. Walk session JSONs and delete their WAV based on processing status
    for json_path in path.glob("session_*.json"):
        data = _read_session(json_path)
        if not data:
            continue

        def owned(p: Path) -> bool:
            if (on_unknown_host(p, [own_folder, *client_folders])
                    or not p.is_file()):
                return False
            if not _own_audio(p, json_path.stem.removeprefix("session_"),
                              _base_name(data), own_folder, client_folders):
                logger.warning(
                    "Retention: %s names a file that is not this app's "
                    "audio; left alone", json_path.name)
                return False
            return True

        # Collect every audio file this session owns: the primary in
        # the recordings dir + every copy placed in a client's
        # Designated Folder. We do NOT bail when the primary is gone —
        # a previous pass may have deleted it while the (often larger)
        # client-folder copies linger. Skipping here is exactly why
        # client folders never got cleaned.
        candidates: list[tuple[Path, bool]] = []  # (path, is_client_copy)
        # A phone's recording is an .m4a beside the session file, named
        # there without its folder, or no longer once it was processed.
        own = ([json_path.with_suffix(ext) for ext in (".wav", ".m4a")]
               if data.get("audio_path") else [])
        # Not before it was processed: it is dated when it was recorded,
        # which can be weeks before it synced, and the phone keeps no copy.
        named = [(raw, False) for raw in (data.get("audio_path"), *own)
                 if _is_processed(data)
                 or not str(raw).lower().endswith(".m4a")] + [
            (copy, True) for copy in _exported(data)]
        for raw, is_copy in named:
            try:
                audio = Path(raw or "")
                if all(audio != c[0] for c in candidates) and owned(audio):
                    candidates.append((audio, is_copy))
            except (OSError, TypeError, ValueError):
                # Not a path, or in a folder that can't be read now.
                continue
        if not candidates:
            continue

        # Age: prefer started_at; else the oldest candidate's mtime
        # (works even when the primary is already gone).
        age_days = _days_since(data, now)
        if age_days is None:
            try:
                oldest = min(c[0].stat().st_mtime for c in candidates)
                age_days = (now - datetime.datetime.fromtimestamp(
                    oldest)).total_seconds() / 86400
            except (OSError, ValueError):
                continue

        processed = _is_processed(data)
        threshold = processed_days if processed else unprocessed_days
        if threshold <= 0:
            continue
        if age_days < threshold:
            continue

        for fpath, is_client_copy in candidates:
            try:
                file = fpath.expanduser().resolve()
                if file in counted or (
                        is_client_copy and not copies.due(fpath)):
                    continue
                size = fpath.stat().st_size
                if not dry_run:
                    fpath.unlink()
                counted.add(file)
                bytes_freed += size
                deleted_count += 1
                if processed:
                    processed_deleted += 1
                else:
                    unprocessed_deleted += 1
                where = f"client-folder copy {fpath}" if is_client_copy \
                    else fpath.name
                logger.info(
                    f"Retention: {'(dry run) ' if dry_run else ''}deleted "
                    f"{where} "
                    f"({'processed' if processed else 'unprocessed'}, "
                    f"{age_days:.1f} days old, {format_bytes(size)})"
                )
            except OSError as e:
                logger.warning(f"Retention: could not delete {fpath}: {e}")

    # 1b. Sweep configured client Designated Folders for the recorder's
    #     own audio copies that the per-session pass above can't see
    #     (untracked: older app version, or the session JSON is gone).
    #     Safety: a file is deleted ONLY if its name exactly matches an
    #     export name we can reconstruct from a session JSON and it's
    #     past the age policy — the user's unrelated files in that
    #     folder are never touched.
    for cdir in dict.fromkeys(client_folders):
        # The recordings folder itself was handled above.
        try:
            files = ([] if cdir == own_folder or not cdir.is_dir()
                     else list(cdir.iterdir()))
        except OSError as e:
            logger.warning(f"Retention: could not list {cdir}: {e}")
            continue
        for fpath in files:
            try:
                if not fpath.is_file():
                    continue
                is_orphan = not copies.knows(fpath)
                if is_orphan:
                    # No matching session. Only touch files that look
                    # like the recorder's own output — never the
                    # user's other files in the customer folder.
                    m = (_ORPHAN_NAME_RE.match(fpath.stem)
                         if fpath.suffix.lower() in _AUDIO_EXTS else None)
                    if not m:
                        continue
                    age_days = _days_since({"started_at": m.group(1)}, now)
                    if age_days is None:
                        age_days = (now - datetime.datetime.fromtimestamp(
                            fpath.stat().st_mtime)).total_seconds() / 86400
                    # A finished export, so processed.
                    if not 0 < processed_days <= age_days:
                        continue
                file = fpath.resolve()
                if file in counted or not copies.due(fpath):
                    continue
                processed = copies.processed(fpath)
                size = fpath.stat().st_size
                if not dry_run:
                    fpath.unlink()
                counted.add(file)
                bytes_freed += size
                deleted_count += 1
                if processed:
                    processed_deleted += 1
                else:
                    unprocessed_deleted += 1
                logger.info(
                    f"Retention: {'(dry run) ' if dry_run else ''}deleted "
                    f"{'orphaned (no session) ' if is_orphan else 'untracked '}"
                    f"client-folder copy {fpath} ({format_bytes(size)})"
                )
            except OSError as e:
                logger.warning(
                    f"Retention: could not sweep {fpath}: {e}")

    # 2. Orphaned temp files older than 1 day
    for pattern in ("_recording_*.wav", "_loopback_*.wav"):
        for orphan in path.glob(pattern):
            try:
                mtime = datetime.datetime.fromtimestamp(orphan.stat().st_mtime)
                age_days = (now - mtime).total_seconds() / 86400
                if age_days < 1:
                    continue
                size = orphan.stat().st_size
                if not dry_run:
                    orphan.unlink()
                bytes_freed += size
                orphans_deleted += 1
                deleted_count += 1
                logger.info(
                    f"Retention: {'(dry run) ' if dry_run else ''}deleted "
                    f"orphan {orphan.name} ({format_bytes(size)})"
                )
            except OSError as e:
                logger.warning(f"Retention: could not delete {orphan}: {e}")

    return {
        "deleted_count": deleted_count,
        "bytes_freed": bytes_freed,
        "processed_deleted": processed_deleted,
        "unprocessed_deleted": unprocessed_deleted,
        "orphans_deleted": orphans_deleted,
    }
