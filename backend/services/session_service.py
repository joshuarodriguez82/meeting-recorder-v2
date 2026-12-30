"""
Persists and loads session data as JSON.
Uses atomic write (temp file + rename) to prevent corrupt JSON on crash.
"""

import datetime
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import List, Optional

from core.media_import import AUDIO_EXTS
from models.session import Session
from services._cloud_sync import CloudFileNotReadyError, read_text_hydrated
from services.session_index import SessionIndex
from utils.atomic_io import replace_with_retry
from utils.logger import get_logger
from utils.paths import on_unknown_host, resolve_within
from utils.session_ids import checked_session_id, is_session_id

logger = get_logger(__name__)


class SessionService:
    """Handles JSON serialization of Session objects.

    list_sessions() perf note: the session_*.json files on disk are the
    ONLY source of truth. When `index_db_path` is given (and
    `index_enabled` is True — the default), list_sessions() is served
    from a disposable SQLite cache (services/session_index.py) that
    re-stats every file on every call but only re-parses JSON for files
    whose (mtime, size) changed. Deleting that .db file, running with a
    corrupt one, or passing index_enabled=False all degrade to exactly
    the direct-scan behaviour this class has always had — see
    _list_sessions_direct(). The index is NEVER the only place a piece
    of session data lives.
    """

    def __init__(
        self,
        recordings_dir: str,
        extra_dirs=None,
        index_enabled: bool = True,
        index_db_path: Optional[str] = None,
    ):
        self._recordings_dir = Path(recordings_dir)
        self._recordings_dir.mkdir(parents=True, exist_ok=True)
        # Additional roots to READ sessions from (never written to).
        #
        # Field report 2026-08-07: a user with hundreds of recordings saw
        # ~15 in the app. Cause was structural, not data loss — scanning
        # was a single non-recursive glob over exactly one directory, so
        # every session recorded while RECORDINGS_DIR pointed somewhere
        # else stayed on disk and permanently invisible. Nothing migrated
        # them and nothing reported them missing.
        #
        # Reads now span the primary dir plus any extra roots, and recurse
        # into subfolders. Writes still go only to _recordings_dir, so the
        # extra roots are strictly an archive view.
        self._extra_dirs = [Path(d) for d in (extra_dirs or []) if str(d).strip()]
        # Roots that failed during the most recent list_sessions() walk.
        # Surfaced through scan_report() so an unreachable cloud folder
        # is visible rather than inferred from a short session list.
        self._last_root_errors: list = []

        # Kill switch (Settings.session_index_enabled, default True) plus
        # a concrete DB path are both required for the index to engage.
        # No path -> no index, full stop; nothing here ever guesses a
        # location on its own (server.py always passes USER_DATA_DIR /
        # "session_index.db" — next to config.env and the log files,
        # deliberately NEVER inside a recordings/archive root, which can
        # be cloud-synced and would corrupt a SQLite file living on it).
        self._index: Optional[SessionIndex] = None
        if index_enabled and index_db_path:
            try:
                self._index = SessionIndex(index_db_path)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    f"Could not initialize session index at "
                    f"{index_db_path} ({e}); falling back to direct "
                    f"disk scans.")
                self._index = None

    @property
    def recordings_dir(self) -> Path:
        """Public read-only accessor — used by SearchService to find
        per-session embedding sidecar files (session_<id>.embeddings.npz
        / .embeddings.json)."""
        return self._recordings_dir

    def scan_roots(self) -> List[Path]:
        """Public accessor for the resolved, de-duplicated set of
        directories sessions are read from (primary + archive roots).

        Used by server.py to confine paths pulled out of a session's
        JSON (audio_path, screenshot paths) to trusted directories
        before serving them — session JSON files are synced between
        machines through cloud storage, so they are not fully trusted
        local input."""
        return self._scan_roots()

    def _scan_roots(self) -> List[Path]:
        """Every directory sessions are READ from, de-duplicated and
        with nested roots collapsed (a root inside another root would
        otherwise double-count under the recursive walk)."""
        roots: List[Path] = []
        seen = set()
        # Primary first, deliberately: ordering decides whose sessions
        # survive if a later root misbehaves (see list_sessions()).
        for d in [self._recordings_dir, *self._extra_dirs]:
            try:
                rd = d.expanduser().resolve()
            except OSError as e:
                logger.warning(f"Skipping unresolvable root {d}: {e}")
                continue
            key = str(rd).lower()
            if key in seen:
                continue
            try:
                if not rd.is_dir():
                    continue
            except OSError as e:
                # An offline network mount can raise rather than return
                # False. Treat it as absent, never as fatal.
                logger.warning(f"Root {rd} not reachable ({e}); skipping")
                continue
            seen.add(key)
            roots.append(rd)
        # Drop any root contained within another to avoid double-walking.
        pruned: List[Path] = []
        for r in roots:
            if any(r != o and o in r.parents for o in roots):
                continue
            pruned.append(r)
        return pruned

    def scan_report(self) -> dict:
        """Where sessions were found and what got skipped.

        Exists because every skip below is silent: an un-hydrated cloud
        placeholder, a truncated JSON, a non-dict file — each is logged
        and dropped, which renders identically to "you have no sessions".
        That ambiguity has now caused three separate field reports, so
        the counts are exposed rather than only logged.

        `primary_dir` and `visible_in_app` live here rather than in the
        /sessions/diagnostics endpoint handler (field report 2026-08-10:
        a user with 74 session files on disk saw 24 in the app and the
        only way to find out why was a PowerShell script, because this
        data existed internally but the endpoint that read it tacked
        `primary_dir`/`visible_in_app` on after the fact instead of
        scan_report() owning them — a second call site that could drift
        out of sync with what list_sessions() actually does). One
        method computes the full picture; the endpoint is a thin
        pass-through.
        """
        # `copies`: files of a meeting that was already counted, in another
        # folder. The list shows each meeting once. The name has to be the
        # same too: another file with that id inside is a meeting that is
        # not shown, which must not pass for a copy.
        seen: set = set()
        report = {"roots": [], "total": 0, "skipped": 0, "copies": 0,
                  "skipped_detail": [], "unreachable_roots": [],
                  "primary_dir": str(self._recordings_dir),
                  "visible_in_app": 0}
        for root in self._scan_roots():
            found = 0
            try:
                candidates = list(root.rglob("session_*.json"))
            except OSError as e:
                # Same isolation rule as list_sessions(): report the
                # failed root, keep scanning the rest.
                report["unreachable_roots"].append(
                    {"path": str(root), "error": str(e)})
                report["roots"].append({"path": str(root),
                                        "session_files": 0,
                                        "unreachable": True})
                continue
            for path in candidates:
                if "." in path.stem:
                    continue
                found += 1
                try:
                    data = json.loads(read_text_hydrated(path))
                    if not isinstance(data, dict):
                        raise ValueError("root is not a JSON object")
                    this = (data.get("session_id"), path.name)
                    report["copies"] += this in seen
                    seen.add(this)
                except CloudFileNotReadyError:
                    report["skipped"] += 1
                    report["skipped_detail"].append(
                        {"path": str(path), "reason": "cloud placeholder not downloaded"})
                except Exception as e:
                    report["skipped"] += 1
                    report["skipped_detail"].append(
                        {"path": str(path), "reason": str(e)})
            report["roots"].append({"path": str(root), "session_files": found,
                                    "unreachable": False})
            report["total"] += found
        # Keep the payload bounded — the count is what matters.
        report["skipped_detail"] = report["skipped_detail"][:50]
        # What the user actually sees in the Sessions list, computed the
        # exact same way the Sessions view does (same dedupe-by-mtime
        # rule) so this number can never drift from list_sessions()'s.
        report["visible_in_app"] = len(self.list_sessions())
        return report

    def save(self, session: Session) -> str:
        """
        Serialize a session to a JSON file using an atomic write.

        Writes to a temporary file first, then renames it to the final path.
        This ensures the target file is never left in a half-written state
        if the process is interrupted mid-write.

        Args:
            session: The completed Session object.

        Returns:
            The path of the saved JSON file.

        Raises:
            OSError: If writing or renaming fails.
        """
        final_path = (self._recordings_dir / "session_{}.json".format(
            checked_session_id(session.session_id)))
        data = json.dumps(session.to_dict(), indent=2, ensure_ascii=False)

        # FIX #10: write to temp file in same directory, then atomic rename
        try:
            fd, tmp_path = tempfile.mkstemp(
                dir=self._recordings_dir,
                suffix=".json.tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())  # Flush OS buffers before rename
                replace_with_retry(tmp_path, final_path)
            except Exception:
                # Clean up temp file if rename or write fails
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            raise OSError(f"Failed to save session {session.session_id}: {e}") from e

        logger.info(f"Session atomically saved: {final_path}")
        return str(final_path)

    def _resolve_json(self, session_id: str) -> Optional[Path]:
        """Find the session_<id>.json file across every root, preferring
        the primary dir's normal (non-recursive) location for the common
        case and otherwise the newest copy across all roots.

        Field report 2026-08-07: list_sessions() was made multi-root and
        recursive, but load() still hard-coded
        ``self._recordings_dir / f"session_{id}.json"`` — a session that
        list_sessions() found only under an archive root (or nested in a
        primary-dir subfolder) would 404 the moment a user clicked it,
        even though it was right there in the list. The two methods MUST
        agree on which copy is canonical when a session exists in more
        than one place, so this uses the exact same newest-mtime rule
        list_sessions() uses for its cross-root dedupe — otherwise the
        list shows one version and clicking it opens another.
        """
        candidates = self._resolve_json_candidates(session_id)
        return candidates[0] if candidates else None

    def _resolve_json_candidates(self, session_id: str) -> List[Path]:
        """Every copy of this session's JSON, newest first.

        ``_resolve_json`` returns the head of this list — the canonical
        copy. The REST of the list is the fallback that keeps a locked
        or half-synced copy from costing the user a session that is
        readable somewhere else on the same machine (see ``load``).
        """
        if not is_session_id(session_id):
            return []
        target_name = f"session_{session_id}.json"
        found: List[tuple] = []
        for root in self._scan_roots():
            try:
                paths = list(root.rglob(target_name))
            except OSError as e:
                # An offline or misbehaving mount must never hide the
                # copies under the roots that ARE reachable — the same
                # isolation rule list_sessions() uses.
                logger.warning(f"Skipping unreadable root {root}: {e}")
                continue
            for path in paths:
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                found.append((mtime, str(path), path))
        # Newest first; path string breaks ties so the order is stable
        # across calls rather than filesystem-walk order.
        found.sort(key=lambda t: (-t[0], t[1]))
        return [path for _, _, path in found]

    @staticmethod
    def _emit_read_fallback_reason(errors: List[str]) -> str:
        """Reason code for the LAST failure before the fallback won.

        Codes, never prose or paths — the event log rejects both (see
        utils/events._scrub)."""
        last = errors[-1].lower() if errors else ""
        if "corrupt" in last:
            return "corrupt"
        if "disappeared" in last:
            return "vanished"
        if "permission" in last or "errno 13" in last or "in use" in last:
            return "locked"
        return "unreadable"

    def load(self, session_id: str) -> Optional[dict]:
        """Load a session JSON by ID. Returns the dict as it was saved,
        with the audio path of a file that is there (see audio_file).

        Reads with ``utf-8-sig`` so a leading UTF-8 BOM (which PowerShell's
        ``Set-Content -Encoding UTF8`` emits by default, and which external
        recovery scripts therefore tend to inadvertently produce) doesn't
        cause a silent skip in ``list_sessions()``. Field repro
        2026-06-15: a recovered session was invisible in the UI because
        the recovery script wrote the JSON with a BOM, and the previous
        ``open(... encoding='utf-8')`` here raised JSONDecodeError on the
        BOM byte. ``utf-8-sig`` is a strict superset — files without a
        BOM still decode identically.

        Resolves across every root (see _resolve_json) — a session that
        exists only under an archive root must still load, not 404.

        A COPY THAT WILL NOT OPEN IS NOT A SESSION THAT DOES NOT EXIST
        (field repro 2026-09-10). This used to be a plain ``open()`` on
        whichever copy was newest. Merging two speakers saved the
        session and queued its export; the export's archive step
        rewrote the copy under a Google Drive stream mount,
        which made THAT copy the newest; the UI's refresh 90ms later
        resolved to it and got ``PermissionError: [Errno 13]`` because
        the sync client still had it open. The request 500'd, the
        Speakers list stayed stale, and the next click landed on a
        speaker the merge had already removed — surfacing as "Speaker
        not on this session", which pointed at nothing real.

        The local copy was sitting right there and was perfectly
        readable the whole time. So: read through the cloud-aware
        reader (which retries a lock or an un-hydrated placeholder),
        and if the newest copy still will not open, fall back to the
        next one rather than failing the read. Only when NO copy opens
        does this raise — and then it says which paths it tried.

        Falling back can briefly disagree with list_sessions() about
        which copy is canonical. That is the right trade: the
        disagreement is transient and invisible, while the alternative
        is a 500 on a session the machine can read."""
        candidates = self._resolve_json_candidates(session_id)
        if not candidates:
            logger.warning(
                f"Session file not found for {session_id} in any root")
            return None

        errors: List[str] = []
        for index, path in enumerate(candidates):
            # PATIENCE ONLY WHERE IT BUYS SOMETHING. The reader's full
            # retry budget is ~3s, which is right for an un-hydrated
            # placeholder that nothing else can supply — and far too
            # slow for a UI refresh when an identical copy is readable
            # on local disk. So every copy but the last gets a brief
            # nudge, and the last one gets the full budget.
            last = index == len(candidates) - 1
            try:
                raw = (read_text_hydrated(path) if last
                       else read_text_hydrated(path, retries=2, delay=0.1))
            except FileNotFoundError:
                # Deleted between the scan and the read — a retention
                # sweep or another device. Try the next copy.
                errors.append(f"{path}: disappeared during the read")
                continue
            except OSError as e:
                logger.warning(
                    f"Could not read {path} for {session_id} ({e}); "
                    f"trying another copy")
                errors.append(f"{path}: {e}")
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                # A corrupt copy is a real problem, but not a reason to
                # ignore an intact one somewhere else.
                logger.warning(f"Corrupt session file {path}: {e}")
                # Keep this exact phrasing: it is what the rest of the
                # app (and its tests) recognise a corrupt session by.
                errors.append(f"Corrupt session file {path}: {e}")
                continue
            if not isinstance(data, dict):
                errors.append(f"Corrupt session file {path}: not a session")
                continue
            # The id is the one the file is named after. The one inside
            # can be another meeting's, and saving would overwrite it.
            data["session_id"] = session_id
            audio = self.audio_file(
                session_id, data.get("audio_path"), path.parent)
            if audio:
                data["audio_path"] = audio
            if index > 0:
                # The preferred copy did not open and this one did.
                # Recorded as a countable event, not just a log line,
                # so a diagnostics bundle can answer "is this still
                # happening?" — zero means the condition stopped, and a
                # count means it happened and was survived. No paths:
                # the event log scrubs them by design.
                try:
                    from utils import events
                    events.emit(
                        events.SESSION_READ_FALLBACK,
                        session_id=session_id,
                        reason=self._emit_read_fallback_reason(errors),
                        skipped=index,
                        candidates=len(candidates))
                except Exception as e:  # noqa: BLE001
                    # Telemetry must never cost the read it is reporting.
                    logger.debug(f"Could not record read-fallback event: {e}")
            return data

        raise ValueError(
            f"Session {session_id} was found in {len(candidates)} "
            f"location(s) but none could be read: "
            + "; ".join(errors))

    def load_full(self, session_id: str) -> Optional[Session]:
        """Load a session and rebuild the full Session object."""
        data = self.load(session_id)
        if data is None:
            return None
        session = Session.from_dict(data)
        if session.audio_path and not self._may_open_audio(
                session_id, session.audio_path):
            logger.warning(
                "Session %s names a file that is not audio in one of the "
                "recordings folders; not using it", session_id)
            session.audio_path_not_used = str(session.audio_path)
            session.audio_path = None
        return session

    def audio_file(self, session_id: str, named: object,
                   folder: Optional[Path] = None,
                   roots: Optional[List[Path]] = None) -> Optional[str]:
        """The sound file that ``named`` in a session file means, or None.

        A recording made on a phone names its file without a folder, and a
        folder shared by two computers holds the other one's path. So a
        path that can't be used here leads to the file of the same name
        in ``folder``, where the session file is, or in the recordings
        folder, where people are told to move one.

        ``roots`` saves looking the folders up again for each session."""
        if not named or not isinstance(named, (str, Path)):
            return None
        if roots is None:
            roots = self._scan_roots()
        try:
            if (not on_unknown_host(named, roots)
                    and Path(named).expanduser().is_absolute()
                    and Path(named).expanduser().is_file()
                    and self._may_open_audio(session_id, named, roots)):
                return str(named)
        except (OSError, ValueError, RuntimeError):
            pass
        # The last two are for a phone's recording that was processed on
        # another computer: that one has the WAV, here is the .m4a.
        names = dict.fromkeys((re.split(r"[\\/:]", str(named))[-1],
                               f"session_{session_id}.wav",
                               f"session_{session_id}.m4a"))
        for near in dict.fromkeys((folder or self._recordings_dir,
                                   self._recordings_dir)):
            for name in names:
                path = near / name
                try:
                    if (path.suffix.lower() not in AUDIO_EXTS
                            or not path.is_file()):
                        continue
                    # A file in the folder itself needs no more looking
                    # at, and a link has to stay in the folder.
                    if not path.is_symlink():
                        return str(path)
                    found = resolve_within(path, [near.resolve()])
                except (OSError, ValueError):
                    continue
                if found and found.suffix.lower() in AUDIO_EXTS:
                    return str(found)
        return None

    def _may_open_audio(self, session_id: str, raw: object,
                        roots: Optional[List[Path]] = None) -> bool:
        """Whether the audio path in a session file is one to open.

        Everything that has a session reads that file: it is transcribed,
        and the transcript goes to the AI provider; it is copied to the
        client's folder; its header is repaired in place. Session files
        are synced, so one could name any file on this computer. A path
        with no file, such as another computer's, does no harm and keeps
        its own error message. A recording this app made is fine wherever
        it is: it stays behind when the recordings folder is changed."""
        if roots is None:
            roots = self._scan_roots()
        if on_unknown_host(raw, roots):
            return False
        try:
            path = Path(raw).expanduser()    # type: ignore[arg-type]
            if not path.exists():
                return True
        except (OSError, TypeError, ValueError, RuntimeError):
            return False
        return (path.suffix.lower() in AUDIO_EXTS
                and ((path.resolve() if path.is_symlink() else path).name
                     .startswith(f"session_{session_id}.")
                     or resolve_within(raw, roots) is not None))

    def _build_summary(self, session_id: str, data: dict) -> dict:
        """The list_sessions() summary shape for one already-parsed
        session JSON dict. Pure function of (session_id, data) — no I/O
        — so it's shared verbatim by the direct scan and by the index's
        parse callback, and both are guaranteed to produce identical
        summaries for identical file content. Whether the audio is there
        is not in the file: see _look_for_audio."""

        # Duration from started/ended_at
        duration_s = 0
        try:
            started = data.get("started_at")
            ended = data.get("ended_at")
            if started and ended:
                s = datetime.datetime.fromisoformat(started)
                e = datetime.datetime.fromisoformat(ended)
                duration_s = max(0, int((e - s).total_seconds()))
        except Exception:
            pass

        return {
            "session_id": session_id,
            "display_name": data.get("display_name") or f"Session {session_id}",
            "started_at": data.get("started_at"),
            "ended_at": data.get("ended_at"),
            "duration_s": duration_s,
            "audio_path": data.get("audio_path"),
            "audio_exists": False,
            "has_transcript": bool(data.get("segments")),
            "has_summary": bool(data.get("summary")),
            "has_action_items": bool(data.get("action_items")),
            "has_requirements": bool(data.get("requirements")),
            "has_decisions": bool(data.get("decisions")),
            "client": data.get("client", "") or "",
            "project": data.get("project", "") or "",
            # How `client` got there — see Session.client_source. Carried
            # on the summary (not just the full JSON) so the Sessions
            # list and the session header can label an auto-tagged
            # client without a second fetch, and so a deliberately
            # untagged ("ambiguous") auto-recording can explain itself.
            "client_source": data.get("client_source") or None,
            "client_source_detail": data.get("client_source_detail") or None,
            "action_items": data.get("action_items", "") or "",
            "summary": data.get("summary", "") or "",
            "decisions": data.get("decisions", "") or "",
            "requirements": data.get("requirements", "") or "",
            # Attendees are lightweight (email strings) and let the
            # Record view auto-tag client from the current calendar
            # meeting's attendees without an extra per-session fetch.
            "attendees": list(data.get("attendees") or []),
            # Compact map of speaker_id -> display_name so list-side
            # consumers (Follow-ups, Commitments) can resolve labels
            # like "SPEAKER_03" that the LLM extracted into a typed
            # human name when the user has renamed that speaker.
            # Omitting empty display_names so the wire is small —
            # the resolver treats a missing key as "no rename yet".
            "speakers": {
                sid: sd.get("display_name", "")
                for sid, sd in (data.get("speakers") or {}).items()
                if sd.get("display_name")
            },
            # Audio integrity flags — set when WAV duration disagrees
            # significantly with the recording window. Lets the
            # Sessions list render a warning chip without loading
            # the full session JSON.
            "audio_integrity_warning":
                data.get("audio_integrity_warning"),
            "audio_actual_duration_s":
                data.get("audio_actual_duration_s"),
            "audio_expected_duration_s":
                data.get("audio_expected_duration_s"),
            # Auto-process failure (retries exhausted). Lets the
            # Sessions list badge a failed session so it doesn't sit
            # silently unprocessed.
            "processing_error": data.get("processing_error"),
            # Read-only sync-integrity finding (mic/loopback drift or
            # dropped frames vs wall-clock). Surfaced as an info chip.
            "sync_warning": data.get("sync_warning"),
            # Other participants not recorded (system audio never
            # arrived). A warning chip, not an info one — see
            # Session.capture_warning.
            "capture_warning": data.get("capture_warning"),
            # When it was imported (None for a recording made here) — the
            # list keeps a fresh import on top, since its meeting date
            # can be days back. See Session.imported_at.
            "imported_at": data.get("imported_at"),
            # How long finalize (WAV merge + optional AEC) took, kept
            # separate from duration_s (the capture window) so a slow
            # post-process never reads as missing audio. See
            # Session.finalize_duration_s.
            "finalize_duration_s": data.get("finalize_duration_s"),
            # Offline AEC decision for this session's finalize, if the
            # toggle was on. See Session.aec_outcome for the shape.
            "aec_outcome": data.get("aec_outcome"),
            # Finalize-in-progress state — lets the Sessions list show
            # "Finalizing…" / "Finalize failed" without loading the full
            # session JSON, and lets recovery_service's startup sweep
            # find every "finalizing" session by scanning summaries
            # instead of every session's full JSON. See
            # Session.finalize_status for the three-state contract.
            "finalize_status": data.get("finalize_status"),
            # So the Sessions list's finalize banner can say what is
            # actually running. Without it the banner named echo
            # cancellation on every finalize, including the ones where
            # AEC was off and correctly not running.
            "finalize_aec_requested": bool(
                data.get("finalize_aec_requested") or False),
            "finalize_started_at": data.get("finalize_started_at"),
            "finalize_error": data.get("finalize_error"),
        }

    def _read_and_parse(self, path: Path) -> Optional[dict]:
        """Read + parse one session_*.json into a summary dict (see
        _build_summary), or None if it couldn't be read this round.

        None deliberately does NOT distinguish "cloud placeholder not
        hydrated yet" from "corrupt JSON" from "transient I/O error" —
        callers (direct scan, and the index's parse_fn) both treat every
        such case identically: skip this file for this pass, log why,
        never crash the whole listing over one bad file. Does not touch
        json_path — callers attach that themselves, since the index
        already tracks it as the row's primary key.
        """
        try:
            data = json.loads(read_text_hydrated(path))
        except CloudFileNotReadyError as e:
            # Synced from another device but not downloaded to this
            # disk yet — the "new session created today doesn't show
            # up on the Mac" bug. Log loud + actionable instead of a
            # quiet skip so the cause is obvious.
            logger.error(
                f"Session {path.name} is an un-downloaded cloud "
                f"placeholder; it will appear once the sync client "
                f"finishes downloading it. {e}")
            return None
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"Skipping unreadable session {path.name}: {e}")
            return None
        if not isinstance(data, dict):
            # Belt-and-braces: anything that loads as valid JSON but
            # isn't a dict (legacy list-rooted file, future sidecar
            # we forgot to add to the dotted-stem skip above) gets
            # skipped instead of 500ing the whole endpoint.
            logger.warning(
                f"Skipping non-dict session file {path.name} "
                f"(root is {type(data).__name__}, expected dict)")
            return None

        session_id = data.get("session_id") or path.stem.replace("session_", "")
        if not is_session_id(session_id):
            logger.warning(f"Skipping {path.name}: its session id is not "
                           f"one this app makes")
            return None
        return self._build_summary(session_id, data)

    @staticmethod
    def _dedupe_newest(rows) -> List[dict]:
        """Same session id can legitimately appear under two roots (an
        old recordings dir plus a copy in the current one). Keep the
        newest by file mtime so the app shows the most-processed
        version. `rows` is an iterable of (summary_dict, mtime)."""
        results: List[dict] = []
        seen_ids: dict = {}
        for summary, mtime in rows:
            session_id = summary["session_id"]
            prior = seen_ids.get(session_id)
            if prior is not None and prior[0] >= mtime:
                continue
            if prior is not None:
                # Same id seen in another root; this copy is newer, so it
                # replaces the earlier one in place rather than appending
                # a duplicate row.
                results[prior[1]] = summary
                seen_ids[session_id] = (mtime, prior[1])
            else:
                seen_ids[session_id] = (mtime, len(results))
                results.append(summary)
        results.sort(key=lambda r: r.get("started_at") or "", reverse=True)
        return results

    def list_sessions(self) -> List[dict]:
        """
        Scan every configured root for session_*.json files.
        Returns a list of summaries sorted newest first.

        Recursive and multi-root as of 2026-08-07 (see __init__): a
        single non-recursive glob over one directory hid every session
        recorded before RECORDINGS_DIR was last changed, and every
        session filed into a subfolder.

        Served from the SQLite index when one is configured (see
        __init__ / services/session_index.py). Any failure there —
        missing DB, corrupt file, locked file, schema mismatch it
        couldn't self-heal — falls back to a full direct disk scan for
        that call, never to an error or to stale/wrong data.
        """
        if self._index is not None:
            try:
                return self._list_sessions_indexed()
            except Exception as e:  # noqa: BLE001 - the index is best-effort
                logger.warning(
                    f"Session index read failed ({e}); falling back to "
                    f"a direct disk scan for this call.")
        return self._list_sessions_direct()

    def _list_sessions_direct(self) -> List[dict]:
        """The original always-correct path: walk every root, parse
        every session_*.json, build summaries. No caching."""
        # ONE BAD ROOT MUST NEVER TAKE DOWN THE WHOLE LIST.
        #
        # Field report 2026-08-07: a user configured a Google Drive
        # folder as their Session Archive and their Windows library
        # collapsed from 73 sessions to a handful. Nothing was deleted
        # and the local files were fine — this loop was
        # `paths.extend(root.rglob(...))` with no error handling, so a
        # single OSError from the Drive mount (stream hiccup, transient
        # permission failure, disconnect — routine on cloud filesystems)
        # propagated straight out of list_sessions(), 500'd GET
        # /sessions, and took the LOCAL sessions down with it.
        #
        # Roots are now isolated: a root that fails contributes nothing
        # and is recorded, while every other root still returns its
        # sessions. The primary recordings dir is walked first so a
        # flaky network root can never cost the user their local
        # library. archive_reconcile._scan_session_json already had this
        # guard; this one didn't, and that asymmetry is what shipped.
        self._last_root_errors = []
        paths = []
        for root in self._scan_roots():
            try:
                paths.extend(root.rglob("session_*.json"))
            except OSError as e:
                self._last_root_errors.append({"path": str(root),
                                               "error": str(e)})
                logger.error(
                    f"Session scan of {root} failed ({e}); sessions in "
                    f"other folders are unaffected. If this is a cloud "
                    f"folder, check the sync client is running.")

        rows = []
        for path in paths:
            # Skip sidecar files (session_<id>.commitments.json,
            # session_<id>.item_status.json, …) that share the
            # session_*.json glob but aren't canonical session records.
            # Canonical session IDs are dotless hex; a dot in the stem
            # means a sidecar suffix.
            if "." in path.stem:
                continue
            summary = self._read_and_parse(path)
            if summary is None:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            summary["json_path"] = str(path)
            rows.append((summary, mtime))

        return self._look_for_audio(self._dedupe_newest(rows))

    def _look_for_audio(self, summaries: List[dict]) -> List[dict]:
        """Fill in ``audio_exists``. Looked up for every listing and not
        kept in the index: audio syncs later than the session file, or is
        cleaned up, without the session file changing."""
        roots = self._scan_roots()
        for summary in summaries:
            audio = self.audio_file(
                summary["session_id"], summary["audio_path"],
                Path(summary["json_path"]).parent, roots)
            summary["audio_exists"] = audio is not None
            summary["audio_path"] = audio or summary["audio_path"]
        return summaries

    def _list_sessions_indexed(self) -> List[dict]:
        """Same result as _list_sessions_direct(), but unchanged files
        are served from the SQLite cache instead of being re-parsed.

        Every call re-enumerates the filesystem (stat only — cheap) so
        a session created/edited/deleted on disk is reflected on the
        very next call; there's no separate cache-invalidation path to
        keep in sync with save()/delete()."""
        self._last_root_errors = []
        scanned_roots: List[str] = []
        candidates: dict = {}
        for root in self._scan_roots():
            root_str = str(root)
            try:
                found = list(root.rglob("session_*.json"))
            except OSError as e:
                self._last_root_errors.append({"path": root_str,
                                               "error": str(e)})
                logger.error(
                    f"Session scan of {root} failed ({e}); sessions in "
                    f"other folders are unaffected. If this is a cloud "
                    f"folder, check the sync client is running.")
                continue
            scanned_roots.append(root_str)
            for path in found:
                if "." in path.stem:
                    continue
                try:
                    st = path.stat()
                except OSError:
                    # Can't stat it right now (transient) — skip it as a
                    # candidate this round rather than guessing; any
                    # cached row for it is left untouched (see
                    # SessionIndex.refresh_and_query).
                    continue
                candidates[str(path)] = (st.st_mtime, st.st_size, root_str)

        rows = self._index.refresh_and_query(
            candidates, scanned_roots,
            lambda p: self._read_and_parse(Path(p)),
        )
        return self._look_for_audio(self._dedupe_newest(rows))

    def delete(self, session_id: str) -> None:
        """Delete a session's JSON, audio, log, and search/derived
        sidecars — from EVERY root, not just the primary dir.

        Field report 2026-08-07 (shipped bug): the original delete()
        only removed (".json", ".wav", ".log") from self._recordings_dir.
        Two consequences once multi-root discovery landed:

          (a) The .embeddings.* / .commitments.json / .item_status.json
              sidecars were never cleaned up, so a deleted session's
              chunks stayed live in SearchService's in-memory index and
              Q&A kept citing a session_id that now 404s.
          (b) A copy of the same session in an extra/archive root
              survived the delete and resurrected the session in
              list_sessions() the next time it scanned.

        Embedding sidecars used to be a single ".embeddings.pkl"; since
        the pickle-to-npz/json migration a session may have
        ".embeddings.npz" + ".embeddings.json" (current format), a
        leftover ".embeddings.pkl" (pre-migration, never loaded — see
        services/search_service.py), or both if a rebuild ran before the
        old file was cleaned up. Delete handles all three so nothing —
        current or legacy — survives a delete.

        Best-effort per file: one locked/unreadable file must not stop
        the rest from being cleaned up.
        """
        checked_session_id(session_id)
        primary_suffixes = (
            ".json", ".wav", ".m4a", ".log",
            ".embeddings.npz", ".embeddings.json", ".embeddings.pkl",
            ".commitments.json", ".item_status.json",
            ".channel_attribution.json", ".hub.json",
        )
        for suffix in primary_suffixes:
            p = self._recordings_dir / f"session_{session_id}{suffix}"
            if p.exists():
                try:
                    p.unlink()
                    logger.info(f"Deleted {p.name}")
                except OSError as e:
                    logger.warning(f"Could not delete {p}: {e}")

        # The same in every root's subfolders, the recordings folder's
        # included: a copy anywhere there keeps the meeting in the list. A
        # .wav outside the recordings folder stays, as it was recorded
        # into an earlier one.
        try:
            primary_resolved = self._recordings_dir.expanduser().resolve()
        except OSError:
            primary_resolved = self._recordings_dir
        for root in self._scan_roots():
            names = {f"session_{session_id}{suffix}"
                     for suffix in primary_suffixes
                     if suffix != ".wav" or root == primary_resolved}
            try:
                found = [p for p in root.rglob(f"session_{session_id}.*")
                         if p.name in names]
            except OSError as e:
                logger.warning(f"Could not look for copies in {root}: {e}")
                continue
            for p in found:
                try:
                    p.unlink()
                    logger.info(f"Deleted {p} (another folder)")
                except OSError as e:
                    logger.warning(f"Could not delete {p}: {e}")

    def import_from_file(
        self,
        source_path: str = "",
        display_name: str = "",
        client: str = "",
        project: str = "",
        template: str = "",
        progress=None,
        transcript_path: str = "",
    ) -> Session:
        """
        Import a recording made elsewhere — audio or video, its
        transcript, or both — as a new session.

        A WAV is copied in as-is. Anything else (a Teams / Zoom .mp4,
        an .m4a from a phone) has its sound track extracted to a WAV
        (core/media_import explains why); the original is never moved
        or modified, and a video is not copied — only its audio is
        kept.

        A transcript (core/transcript_import: Teams / Zoom .vtt, .srt,
        Teams .docx) becomes the session's transcript with the speakers
        it names, so processing skips transcription and goes straight
        to the summary. A transcript that names nobody is set aside when
        there is audio — the app's own speaker separation does better
        than one unnamed speaker — and used as-is when there isn't.

        ``session.import_notes`` (not saved) lists anything the caller
        should tell the user.
        """
        from core import media_import, transcript_import

        if not source_path and not transcript_path:
            raise ValueError("Choose a recording, a transcript, or both.")
        src = Path(source_path) if source_path else None
        if src is not None:
            if not src.is_file():
                raise FileNotFoundError(f"File not found: {source_path}")
            if not media_import.is_supported(src):
                raise ValueError(
                    f"Unsupported file type: {src.suffix or '(none)'}. Use "
                    + ", ".join(media_import.SUPPORTED_EXTS) + ".")
        cues = None
        if transcript_path:
            # Read it BEFORE extracting audio: a bad transcript must fail
            # the import before anything is written.
            cues = transcript_import.read_transcript(transcript_path)

        session_id = uuid.uuid4().hex[:8].upper()
        session = Session(session_id=session_id)
        notes: list = []
        recorded_at = None
        duration_s = 0.0
        dst = self._recordings_dir / f"session_{session_id}.wav"
        if src is not None:
            if media_import.needs_extraction(src):
                result = media_import.extract_audio(src, dst, progress=progress)
                duration_s = result.duration_s
                recorded_at = result.recorded_at
            else:
                shutil.copy2(src, dst)
                duration_s = media_import.wav_duration(dst)
            session.audio_path = str(dst)

        if cues is not None:
            names = transcript_import.speaker_names(cues)
            if not names and src is not None:
                notes.append(
                    "The transcript doesn't say who is speaking, so the "
                    "recording is transcribed instead and speakers are "
                    "told apart by voice.")
            else:
                self._apply_transcript(session, cues, names)
                if not names:
                    notes.append(
                        "The transcript doesn't say who is speaking; "
                        "everything is under one speaker.")
                if src is None:
                    duration_s = max(c.end for c in cues)

        named_from = src or Path(transcript_path)
        session.display_name = (display_name or named_from.stem).strip()
        # The container's own recording time when it has one; the file's
        # modified time otherwise (often the download time — the best
        # the file can say).
        session.started_at = recorded_at or datetime.datetime.fromtimestamp(
            named_from.stat().st_mtime)
        # Ended = started + length, so the list shows the real duration
        # instead of 0:00 for every import.
        session.ended_at = session.started_at + datetime.timedelta(
            seconds=duration_s or 0.0)
        if duration_s and src is not None:
            session.audio_actual_duration_s = duration_s
        session.client = client
        session.project = project
        if template:
            session.template = template
        session.imported_at = datetime.datetime.now().isoformat(
            timespec="seconds")
        session.imported_from = named_from.name
        self.save(session)
        session.import_notes = notes
        logger.info(
            f"Imported session {session_id}: "
            f"{src.suffix.lower() if src else 'no'} recording, "
            f"{len(session.segments)} transcript segment(s), "
            f"{duration_s:.0f}s")
        return session

    @staticmethod
    def _apply_transcript(session: Session, cues, names) -> None:
        """Speakers and segments from an imported transcript. Names come
        from the meeting's own roster, so they are shown as given."""
        from models.segment import Segment
        from models.speaker import Speaker

        ids = {name: f"SPEAKER_{i:02d}" for i, name in enumerate(names)}
        session.speakers = {}
        for name, sid in ids.items():
            session.speakers[sid] = Speaker(speaker_id=sid, display_name=name)
        if any(not c.speaker for c in cues):
            # Lines the file doesn't attribute get their own speaker,
            # never the first named one.
            sid = f"SPEAKER_{len(ids):02d}"
            ids[""] = sid
            session.speakers[sid] = Speaker(
                speaker_id=sid,
                display_name="Speaker 1" if not names else "Unknown speaker")
        session.segments = [
            Segment(speaker_id=ids[c.speaker], start=c.start, end=c.end,
                    text=c.text)
            for c in cues
        ]
