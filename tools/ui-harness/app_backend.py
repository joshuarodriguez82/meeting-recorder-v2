"""The real backend, on made-up meetings, for the browser checks.

`stub.py` answers with shapes written by hand, which is enough to look at
a layout. A check of what a screen DOES needs the shapes the app really
sends, so this runs the actual FastAPI app: in its own temporary data
folder, with sign-in off, in safe mode (no auto-record), and without the
speech models, which it never loads.

Every person, client and meeting here is invented.

Usage (from the repository root, in the backend's test environment):
    python tools/ui-harness/app_backend.py [port]      # default 17645

Stop it with Ctrl-C or `kill <the pid it prints>`; the data folder goes
with it.
"""

import datetime
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLIENTS = ("Acme", "Globex", "Initech", "Umbrella", "Hooli", "Northwind")
TOPICS = (
    "design workshop", "weekly status", "discovery call",
    "migration planning", "executive readout", "security review",
    "pilot kickoff",
)
PROJECTS = ("Pilot", "Phase 1", "Phase 2")

SUMMARY = """## Overview
The team agreed the pilot scope and the order of the two migration waves.

## Key points
- Reporting stays on the current platform until wave two is live.
- The billing queue goes first, because it has the clearest call reasons.
"""
ACTIONS = """- [ ] **Jane Doe**: Send the call flow export (due: Friday)
- [ ] **John Roe**: Confirm the test numbers
- [ ] **Richard Poe / Jane Doe**: Book the pilot review
"""
DECISIONS = """## Decision: Start with the {client} billing queue
- **Decided**: The billing queue is migrated first.
- **Rationale**: It has the clearest call reasons.
- **Alternatives considered**: Starting with the smallest queue.
- **Owner**: Jane Doe
- **Impact**: Wave one can be measured in two weeks.

## Decision: Keep the current recordings for 90 days ({client})
- **Decided**: Recordings are kept for 90 days after cutover.
- **Rationale**: The audit team needs them.
- **Owner**: John Roe
"""
REQUIREMENTS = """- Single sign-on before go-live.
- Call recording in every queue.
"""
LINES = (
    ("SPEAKER_00", "If we start with billing, we can measure containment "
                   "in the first two weeks."),
    ("SPEAKER_01", "Agreed. Who owns the call flow export?"),
    ("SPEAKER_00", "I do. You will have it by Friday."),
    ("SPEAKER_02", "And I still need the test numbers before we can book "
                   "the pilot."),
)


def typed_records(session, i: int) -> None:
    """What the engagement register is rolled up from. The same words in
    several meetings are one record there."""
    from models.extraction import (
        ActionItem, Decision, Defect, OpenQuestion, Requirement,
    )
    said = {"session_id": session.session_id,
            "created_at": session.started_at.isoformat()}
    session.requirements_struct = [
        Requirement("Single sign-on before go-live.", kind="constraint",
                    **said),
        Requirement("Call recording in every queue.",
                    status="met" if i >= 40 else "open", **said),
    ]
    session.decisions_struct = [Decision(
        "Start with the billing queue", decided="Billing is migrated first.",
        rationale="It has the clearest call reasons.", owner="Jane Doe",
        **said)]
    session.action_items_struct = [
        ActionItem("Send the call flow export", owner="Jane Doe",
                   due="Friday", **said),
        ActionItem("Confirm the test numbers", owner="John Roe",
                   status="done", **said),
    ]
    session.open_questions = [
        OpenQuestion("Who approves the change window?", source="notes",
                     **said)]
    # One client is in testing.
    if session.client == "Acme":
        session.defects_struct = [Defect(
            "Callers hear silence after the menu", ref="DEF-142",
            severity="high", status="retest", owner="John Roe",
            disposition="in_scope", **said)]


def seed(recordings: Path, count: int = 64) -> None:
    from models.segment import Segment
    from models.session import Session
    from models.speaker import Speaker
    from services.session_service import SessionService

    service = SessionService(str(recordings))
    now = datetime.datetime.now().replace(
        hour=10, minute=0, second=0, microsecond=0)
    for i in range(count):
        client = CLIENTS[i % len(CLIENTS)]
        session = Session(f"demo{i:04d}")
        session.display_name = f"{client} {TOPICS[i % len(TOPICS)]}"
        session.client = client
        session.project = PROJECTS[i % len(PROJECTS)]
        session.started_at = now - datetime.timedelta(days=i, minutes=7 * i)
        session.ended_at = session.started_at + datetime.timedelta(
            minutes=25 + (i * 7) % 40)
        session.attendees = ["Jane Doe", "John Roe", "Richard Poe"]
        # Two meetings nobody has processed yet: what the Sessions badge
        # counts. The rest are complete.
        if i not in (3, 5):
            session.speakers = {
                "SPEAKER_00": Speaker("SPEAKER_00", "Jane Doe"),
                "SPEAKER_01": Speaker("SPEAKER_01", "John Roe"),
                "SPEAKER_02": Speaker("SPEAKER_02", ""),
            }
            session.segments = [
                Segment(speaker_id=who, start=12.0 * n, end=12.0 * n + 9,
                        text=text)
                for n, (who, text) in enumerate(LINES)
            ]
            session.summary = SUMMARY
            session.action_items = ACTIONS
            session.decisions = DECISIONS.format(client=client)
            session.requirements = REQUIREMENTS
            typed_records(session, i)
        audio = recordings / f"session_{session.session_id}.wav"
        audio.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
                          b"\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00"
                          b"\x02\x00\x10\x00data\x00\x00\x00\x00")
        session.audio_path = str(audio)
        service.save(session)


def seed_briefing(recordings: Path) -> None:
    """Today's briefing, as it is stored after an import."""
    from services.daily_briefing_service import DailyBriefingService
    DailyBriefingService(recordings).save_parsed({
        "top_priority": {
            "title": "Send Acme the call flow export",
            "detail": "The migration team is waiting for it.",
            "why": "The design workshop is tomorrow."},
        "needs_response": [
            {"title": "Confirm the test numbers", "who": "Jane Roe",
             "detail": "She asked twice in the project chat.",
             "due": "Today", "source": "Teams"},
            {"title": "Approve the change window", "who": "John Doe",
             "source": "Email"},
        ],
        "agenda": [
            {"title": "Acme design workshop", "time": "9:00 AM",
             "duration": "1h", "role": "host", "meeting_type": "discovery",
             "client": "Acme", "attendees": ["Jane Roe"],
             "notes": "Bring the queue list."},
            {"title": "Globex weekly status", "time": "11:00 AM",
             "duration": "30m", "role": "attendee", "status": "cancelled",
             "meeting_type": "status", "client": "Globex"},
        ],
        "schedule_notes": ["No break between 1 PM and 4 PM."],
        "fyi": [{"title": "Initech renewed for a year",
                 "detail": "Signed on Monday.", "category": "client"}],
    }, raw_text="Made up for the browser checks.")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 17645
    with tempfile.TemporaryDirectory(prefix="mr-ui-") as tmp:
        os.environ.update({
            # Before any app import: settings reads this at import time.
            "MEETING_RECORDER_DATA_DIR": tmp,
            "HOME": tmp,
            "RECORDINGS_DIR": str(Path(tmp) / "recordings"),
            "MEETING_RECORDER_AUTH_DISABLED": "1",
            "MEETING_RECORDER_SAFE_MODE": "1",
            "MEETING_RECORDER_SKIP_DEP_REPAIR": "1",
            "ANTHROPIC_API_KEY": "",
        })
        sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]
        os.chdir(ROOT / "backend")
        (Path(tmp) / "recordings").mkdir()
        from _app_import import import_app
        app = import_app()
        seed(Path(tmp) / "recordings")
        seed_briefing(Path(tmp) / "recordings")

        import uvicorn
        print(f"real backend on http://127.0.0.1:{port} (pid {os.getpid()})",
              flush=True)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
