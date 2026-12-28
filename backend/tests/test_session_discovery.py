"""Session discovery across roots and subfolders.

Field report 2026-08-07: a user with hundreds of recordings saw ~15 in
the app. Nothing was lost — discovery was a single non-recursive glob
over one directory, so sessions recorded while RECORDINGS_DIR pointed
somewhere else, or filed into a subfolder, were permanently invisible.
"""

import json

from services.session_service import SessionService


def _write(d, sid, *, name=None, mtime=None, summary=None):
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"session_{sid}.json"
    p.write_text(json.dumps({
        "session_id": sid,
        "display_name": name or f"Meeting {sid}",
        "started_at": f"2026-01-01T00:00:{int(sid[-2:]) % 60:02d}",
        "summary": summary or "",
    }), encoding="utf-8")
    if mtime is not None:
        import os
        os.utime(p, (mtime, mtime))
    return p


def test_finds_sessions_in_subfolders(tmp_path):
    """A single non-recursive glob was the original bug."""
    root = tmp_path / "recordings"
    _write(root, "AA01")
    _write(root / "2025", "AA02")
    _write(root / "2025" / "archive", "AA03")

    svc = SessionService(str(root))
    ids = {s["session_id"] for s in svc.list_sessions()}
    assert ids == {"AA01", "AA02", "AA03"}


def test_finds_sessions_in_extra_roots(tmp_path):
    """Sessions recorded under a previous RECORDINGS_DIR stay reachable."""
    current = tmp_path / "current"
    old = tmp_path / "old-library"
    _write(current, "BB01")
    _write(old, "BB02")
    _write(old / "nested", "BB03")

    svc = SessionService(str(current), extra_dirs=[str(old)])
    ids = {s["session_id"] for s in svc.list_sessions()}
    assert ids == {"BB01", "BB02", "BB03"}


def test_same_session_in_two_roots_is_not_duplicated(tmp_path):
    """An old dir and the current one can hold the same session; show
    one row, and prefer the newer (more-processed) copy."""
    current = tmp_path / "current"
    old = tmp_path / "old"
    _write(old, "CC01", name="stale", summary="", mtime=1_000_000)
    _write(current, "CC01", name="fresh", summary="done", mtime=2_000_000)

    svc = SessionService(str(current), extra_dirs=[str(old)])
    rows = svc.list_sessions()
    assert len(rows) == 1
    assert rows[0]["display_name"] == "fresh"
    assert rows[0]["has_summary"] is True


def test_older_copy_does_not_override_newer_regardless_of_scan_order(tmp_path):
    """Same as above with the mtimes swapped, so the result can't be an
    artifact of which root happens to be walked first."""
    current = tmp_path / "current"
    old = tmp_path / "old"
    _write(old, "DD01", name="newer", summary="done", mtime=2_000_000)
    _write(current, "DD01", name="older", summary="", mtime=1_000_000)

    svc = SessionService(str(current), extra_dirs=[str(old)])
    rows = svc.list_sessions()
    assert len(rows) == 1
    assert rows[0]["display_name"] == "newer"


def test_nested_extra_root_is_not_double_counted(tmp_path):
    """An archive root inside the primary dir must not yield two rows
    for the same file under the recursive walk."""
    root = tmp_path / "recordings"
    inner = root / "archive"
    _write(root, "EE01")
    _write(inner, "EE02")

    svc = SessionService(str(root), extra_dirs=[str(inner)])
    rows = svc.list_sessions()
    assert len({r["session_id"] for r in rows}) == len(rows) == 2


def test_sidecars_still_ignored(tmp_path):
    root = tmp_path / "recordings"
    _write(root, "FF01")
    (root / "session_FF01.commitments.json").write_text("{}", encoding="utf-8")
    (root / "session_FF01.item_status.json").write_text("{}", encoding="utf-8")

    svc = SessionService(str(root))
    assert [s["session_id"] for s in svc.list_sessions()] == ["FF01"]


def test_missing_extra_root_is_ignored_not_fatal(tmp_path):
    root = tmp_path / "recordings"
    _write(root, "GG01")
    svc = SessionService(str(root), extra_dirs=[str(tmp_path / "does-not-exist")])
    assert len(svc.list_sessions()) == 1


# ── scan_report: skips become visible ─────────────────────────────────

def test_scan_report_counts_per_root(tmp_path):
    current = tmp_path / "current"
    old = tmp_path / "old"
    _write(current, "HH01")
    _write(old, "HH02")
    _write(old / "deep", "HH03")

    svc = SessionService(str(current), extra_dirs=[str(old)])
    rep = svc.scan_report()
    assert rep["total"] == 3
    assert rep["skipped"] == 0
    by_path = {r["path"]: r["session_files"] for r in rep["roots"]}
    assert sum(by_path.values()) == 3
    assert len(rep["roots"]) == 2


def test_scan_report_surfaces_unreadable_files(tmp_path):
    """The whole point: a file we couldn't read must be COUNTED, not
    silently dropped so it reads as 'you have no sessions'."""
    root = tmp_path / "recordings"
    _write(root, "II01")
    (root / "session_II02.json").write_text("{ this is not json", encoding="utf-8")
    (root / "session_II03.json").write_text('["a list, not an object"]', encoding="utf-8")

    svc = SessionService(str(root))
    rep = svc.scan_report()
    assert rep["total"] == 3          # three candidate files on disk
    assert rep["skipped"] == 2        # two of them unusable
    assert len(svc.list_sessions()) == 1
    reasons = " ".join(d["reason"] for d in rep["skipped_detail"])
    assert reasons  # each skip carries a reason


def test_scan_report_carries_primary_dir_and_visible_in_app(tmp_path):
    """field report 2026-08-10: 74 files on disk, 24 shown in the app,
    and nothing in the UI could say why. primary_dir + visible_in_app
    must come from scan_report() itself (single source), and
    visible_in_app must equal what list_sessions() actually returns —
    not a separately-counted number that could drift from it."""
    root = tmp_path / "recordings"
    _write(root, "JJ01")
    _write(root, "JJ02")
    (root / "session_JJ03.json").write_text("{ broken", encoding="utf-8")

    svc = SessionService(str(root))
    rep = svc.scan_report()
    assert rep["primary_dir"] == str(root)
    assert rep["visible_in_app"] == len(svc.list_sessions()) == 2
    assert rep["total"] == 3
    assert rep["skipped"] == 1


def test_scan_report_marks_healthy_roots_not_unreachable(tmp_path):
    """A root that scanned fine must carry an explicit unreachable:
    False so the frontend can key off the flag on every root uniformly,
    instead of treating "key absent" as also meaning healthy."""
    root = tmp_path / "recordings"
    _write(root, "KK01")

    svc = SessionService(str(root))
    rep = svc.scan_report()
    assert rep["roots"] == [
        {"path": str(root), "session_files": 1, "unreachable": False}
    ]


# ── roaming archive (three-location rule) ─────────────────────────────

def test_archive_root_is_scanned_alongside_local(tmp_path):
    """A Mac and a Windows box each record locally but share a synced
    archive folder; both must see one merged library."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(local, "LOC01")
    _write(archive, "MAC01")
    _write(archive, "MAC02")

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    ids = {s["session_id"] for s in svc.list_sessions()}
    assert ids == {"LOC01", "MAC01", "MAC02"}


def test_local_copy_wins_when_newer_than_archive(tmp_path):
    """This machine just processed a session the archive has an older
    copy of; the local, more-complete one must be what's shown."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(archive, "SH01", name="from-archive", summary="", mtime=1_000_000)
    _write(local, "SH01", name="just-processed", summary="full", mtime=2_000_000)

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    rows = svc.list_sessions()
    assert len(rows) == 1
    assert rows[0]["display_name"] == "just-processed"
    assert rows[0]["has_summary"] is True


def test_load_returns_session_that_exists_only_in_extra_root(tmp_path):
    """Bug 1: list_sessions() found it via the extra root, but load()
    still hard-coded the primary dir and 404'd on click."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    local.mkdir(parents=True, exist_ok=True)
    _write(archive, "ONLY01", name="archive-only")

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    ids = {s["session_id"] for s in svc.list_sessions()}
    assert "ONLY01" in ids

    data = svc.load("ONLY01")
    assert data is not None
    assert data["display_name"] == "archive-only"

    full = svc.load_full("ONLY01")
    assert full is not None
    assert full.session_id == "ONLY01"


def test_load_matches_list_sessions_newest_wins_local_newer(tmp_path):
    """load() must agree with list_sessions() about which copy is
    canonical when the local copy is newer."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(archive, "AG01", name="from-archive", mtime=1_000_000)
    _write(local, "AG01", name="from-local", mtime=2_000_000)

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    rows = svc.list_sessions()
    assert rows[0]["display_name"] == "from-local"
    data = svc.load("AG01")
    assert data["display_name"] == "from-local"


def test_load_matches_list_sessions_newest_wins_archive_newer(tmp_path):
    """Same as above with the mtimes swapped."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(archive, "AG02", name="from-archive", mtime=2_000_000)
    _write(local, "AG02", name="from-local", mtime=1_000_000)

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    rows = svc.list_sessions()
    assert rows[0]["display_name"] == "from-archive"
    data = svc.load("AG02")
    assert data["display_name"] == "from-archive"


# ── delete: sidecars + every root ──────────────────────────────────────

def _touch_sidecars(d, sid, *, wav=False, log=False):
    """Both the current embedding sidecar format (.embeddings.npz +
    .embeddings.json) and a leftover legacy .embeddings.pkl — a real
    deployment can have either, or both if a rebuild ran before the old
    file was cleaned up, so delete() must handle all three."""
    d.mkdir(parents=True, exist_ok=True)
    for suffix in (".embeddings.npz", ".embeddings.json", ".embeddings.pkl",
                   ".commitments.json", ".item_status.json"):
        (d / f"session_{sid}{suffix}").write_text("x", encoding="utf-8")
    if wav:
        (d / f"session_{sid}.wav").write_bytes(b"\x00")
    if log:
        (d / f"session_{sid}.log").write_text("log", encoding="utf-8")


def test_delete_removes_json_and_all_sidecars_from_primary_and_extra_root(tmp_path):
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(local, "DEL01")
    _touch_sidecars(local, "DEL01", wav=True, log=True)
    _write(archive, "DEL01")
    _touch_sidecars(archive, "DEL01")

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    svc.delete("DEL01")

    for d in (local, archive):
        for suffix in (".json", ".embeddings.npz", ".embeddings.json",
                       ".embeddings.pkl", ".commitments.json",
                       ".item_status.json"):
            assert not (d / f"session_DEL01{suffix}").exists(), (
                f"{d / f'session_DEL01{suffix}'} was not removed")
    assert not (local / "session_DEL01.wav").exists()
    assert not (local / "session_DEL01.log").exists()

    assert svc.list_sessions() == []


def test_delete_removes_copy_that_only_exists_in_extra_root(tmp_path):
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    local.mkdir(parents=True, exist_ok=True)
    _write(archive, "DEL02")
    _touch_sidecars(archive, "DEL02")

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    assert any(s["session_id"] == "DEL02" for s in svc.list_sessions())

    svc.delete("DEL02")

    assert not (archive / "session_DEL02.json").exists()
    assert not (archive / "session_DEL02.embeddings.npz").exists()
    assert not (archive / "session_DEL02.embeddings.json").exists()
    assert not (archive / "session_DEL02.embeddings.pkl").exists()
    assert svc.list_sessions() == []


def test_archive_copy_wins_when_newer_than_local(tmp_path):
    """The other machine processed it more recently — its version wins,
    so a stale local stub can't mask a finished summary."""
    local = tmp_path / "local"
    archive = tmp_path / "synced"
    _write(local, "SH02", name="stale-stub", summary="", mtime=1_000_000)
    _write(archive, "SH02", name="processed-elsewhere", summary="full", mtime=2_000_000)

    svc = SessionService(str(local), extra_dirs=[str(archive)])
    rows = svc.list_sessions()
    assert len(rows) == 1
    assert rows[0]["display_name"] == "processed-elsewhere"
    assert rows[0]["has_summary"] is True


# ── one bad root must not take down the list ──────────────────────────

def test_failing_root_does_not_lose_local_sessions(tmp_path, monkeypatch):
    """Field report 2026-08-07: configuring a Google Drive folder as the
    Session Archive collapsed a 73-session library to a handful. The
    scan called root.rglob() unguarded, so one OSError from the cloud
    mount propagated out and took the LOCAL sessions with it."""
    local = tmp_path / "local"
    flaky = tmp_path / "cloud"
    _write(local, "KEEP01")
    _write(local, "KEEP02")
    _write(flaky, "CLOUD01")

    svc = SessionService(str(local), extra_dirs=[str(flaky)])

    real_rglob = type(local).rglob

    def boom(self, pattern):
        if str(self).startswith(str(flaky)):
            raise OSError(5, "Input/output error")
        return real_rglob(self, pattern)

    monkeypatch.setattr(type(local), "rglob", boom)

    ids = {s["session_id"] for s in svc.list_sessions()}
    assert ids == {"KEEP01", "KEEP02"}          # local library survives


def test_failing_root_is_reported_not_silent(tmp_path, monkeypatch):
    """The failure must be visible — a short list that looks like data
    loss is exactly what made this take a whole evening to find."""
    local = tmp_path / "local"
    flaky = tmp_path / "cloud"
    _write(local, "AA01")
    flaky.mkdir(parents=True, exist_ok=True)

    svc = SessionService(str(local), extra_dirs=[str(flaky)])
    real_rglob = type(local).rglob

    def boom(self, pattern):
        if str(self).startswith(str(flaky)):
            raise OSError(5, "Input/output error")
        return real_rglob(self, pattern)

    monkeypatch.setattr(type(local), "rglob", boom)

    svc.list_sessions()
    assert any(str(flaky) in e["path"] for e in svc._last_root_errors)

    rep = svc.scan_report()
    assert any(str(flaky) in r["path"] for r in rep["unreachable_roots"])


def test_unreadable_root_directory_is_skipped_not_fatal(tmp_path, monkeypatch):
    """An offline network mount can raise from is_dir() rather than
    return False."""
    local = tmp_path / "local"
    _write(local, "BB01")
    svc = SessionService(str(local), extra_dirs=[str(tmp_path / "gone")])

    real_is_dir = type(local).is_dir

    def boom(self):
        if self.name == "gone":
            raise OSError(5, "Input/output error")
        return real_is_dir(self)

    monkeypatch.setattr(type(local), "is_dir", boom)
    assert {s["session_id"] for s in svc.list_sessions()} == {"BB01"}


def test_scan_report_tells_a_copy_from_a_missing_meeting(tmp_path):
    """The same meeting in the recordings folder and in an archive is
    listed once. Without a count of those, 279 files and 257 meetings
    looked like 22 lost ones."""
    root, archive = tmp_path / "recordings", tmp_path / "archive"
    for sid in ("LL01", "LL02", "LL03"):
        _write(root, sid)
    for sid in ("LL01", "LL02"):
        _write(archive, sid)
    (archive / "session_LL01.commitments.json").write_text("{}", encoding="utf-8")
    (archive / "session_LL04.json").write_text("{ broken", encoding="utf-8")

    rep = SessionService(str(root), extra_dirs=[str(archive)]).scan_report()
    assert (rep["total"], rep["skipped"], rep["copies"], rep["visible_in_app"]) == (6, 1, 2, 3)


def test_scan_report_does_not_take_a_hidden_meeting_for_a_copy(tmp_path):
    """Two files of different names with one id inside: only one of them
    is listed, so the other one is missing, and that has to show."""
    root = tmp_path / "recordings"
    path = _write(root, "MM01")
    (root / "session_MM02.json").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

    rep = SessionService(str(root)).scan_report()
    assert (rep["total"], rep["copies"], rep["visible_in_app"]) == (2, 0, 1)
