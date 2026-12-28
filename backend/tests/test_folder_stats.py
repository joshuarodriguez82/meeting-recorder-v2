"""How much the recordings folder holds, and how many meetings that is."""
import json

from services.retention_service import folder_stats


def test_a_meetings_own_files_are_not_more_meetings(tmp_path):
    """Each processed meeting has files beside it that are named after
    it, and those counted as meetings too: 257 meetings read as 532."""
    for sid in ("aa01", "aa02"):
        (tmp_path / f"session_{sid}.json").write_text(json.dumps({"session_id": sid}))
        for kind in ("commitments", "item_status", "embeddings"):
            (tmp_path / f"session_{sid}.{kind}.json").write_text("{}")
    (tmp_path / "session_aa01.wav").write_bytes(b"0" * 100)

    stats = folder_stats(str(tmp_path))
    assert stats["session_count"] == 2
    assert stats["wav_count"] == 1
    assert stats["total_bytes"] == sum(p.stat().st_size for p in tmp_path.iterdir())
