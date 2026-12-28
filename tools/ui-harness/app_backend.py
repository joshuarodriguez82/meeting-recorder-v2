"""The real backend, on made-up meetings, for the browser checks.

`stub.py` answers with shapes written by hand, which is enough to look at
a layout. A check of what a screen DOES needs the shapes the app really
sends, so this runs the actual FastAPI app: in its own temporary data
folder, with sign-in off, in safe mode (no auto-record), and without the
speech models, which it never loads.

Every person, client and meeting here is invented.

Usage (from the repository root, in the backend's test environment):
    python tools/ui-harness/app_backend.py [port]      # default 17645

With UI_HARNESS_LONG=1 the library is an awkward one: long names, long
warnings, many people to an action, and an archive folder with copies.
`layout.mjs` looks for what that breaks.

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


LONG_CLIENTS = (
    "Umbrella International Holdings (Northwest Region)", "Acme",
    "Northwind-Traders-Contact-Center-Transformation", "Globex",
)
LONG_PROJECTS = (
    "Contact center migration and workforce planning, phase 2", "Pilot", "",
)
LONG_NAMES = (
    "Umbrella / Acme: contact center migration steering committee and "
    "budget review - 2026-12-21",
    "Weekly status",
    "Northwind_Traders_Discovery_Workshop_Recording_2026-12-18_final_v2",
    "RE: FW: [EXTERNAL] Requirements for the new call flow, the data "
    "platform and everything that depends on them",
)
LONG_ACTIONS = """- [ ] **Doe, Jane [NORTH AMERICA] / Roe, John (Contractor) / Poe, Richard**: Send the call flow export with every queue, the routing profiles, the hours of operation and the list of prompts that still need a recording, so that the migration team can start on the first wave (due: before the steering committee on the second Friday of next month)
- [ ] **SPEAKER_03**: Check https://example.com/a/very/long/address/without/any/space/in/it/that/a/table/cell/has/to/break
- [ ] **Jane Doe**: Book the room
"""
LONG_DECISIONS = """## Decision: Move the billing, claims and roadside assistance queues in one wave instead of three, and keep the current recordings on the old platform
- **Decided**: All three queues are migrated in the first wave.
- **Rationale**: They share the same call flow, the same people and the same reports, and three separate waves would have to be tested three times.
- **Owner**: Doe, Jane [NORTH AMERICA] and Roe, John (Contractor)
"""


def seed_long(recordings: Path, archive: Path, count: int = 60) -> None:
    """Meetings as they are after a year of use. The warnings are what
    the app itself wrote."""
    import shutil

    from core.capture_health import missing_system_audio_warning
    from models.extraction import Defect
    from models.session import Session
    from services.commitments_service import Commitment, CommitmentsService
    from services.session_service import SessionService

    seed(recordings, count)
    service = SessionService(str(recordings))
    commitments = CommitmentsService(service)
    for i in range(count):
        session = service.load_full(f"demo{i:04d}")
        assert isinstance(session, Session)
        session.display_name = LONG_NAMES[i % len(LONG_NAMES)]
        session.client = LONG_CLIENTS[i % len(LONG_CLIENTS)]
        session.project = LONG_PROJECTS[i % len(LONG_PROJECTS)]
        session.attendees = ["Doe, Jane [NORTH AMERICA]", "John Roe"]
        if session.action_items:
            session.action_items = LONG_ACTIONS
            session.decisions = LONG_DECISIONS
            for record in (*session.action_items_struct,
                           *session.decisions_struct):
                record.owner = "Doe, Jane [NORTH AMERICA] / Roe, John"
            session.requirements_struct[0].text = (
                "Every agent signs in once, with the account they have "
                "already, and stays signed in for the whole shift. " * 2)
            session.defects_struct = [Defect(
                "Callers hear silence for up to twenty seconds after the "
                "menu when every agent is on another call",
                ref="DEFECT-2026-000142-NORTHWEST", severity="high",
                status="retest", owner="Doe, Jane [NORTH AMERICA]",
                session_id=session.session_id,
                created_at=session.started_at.isoformat())]
        if i % 5 == 0:
            session.audio_integrity_warning = (
                "The saved audio (14 min) is shorter than the 20-min "
                "capture window \u2014 about 6 min may not have been captured "
                "(a dropped device, contention, or write failure during "
                "recording). This does not include the 0.0-min "
                "finalize/processing step afterward, which is tracked "
                "separately and is never counted as missing audio.")
            session.audio_expected_duration_s = 1200.0
            session.audio_actual_duration_s = 842.0
            session.sync_warning = (
                "Sync integrity: mic captured 14 min of a 20-min window "
                "(~358s behind real time); mic and system-audio tracks "
                "drifted ~357s apart.")
        elif i % 5 == 1:
            session.sync_warning = ("Sync integrity: mic and system-audio "
                                    "tracks drifted ~2s apart.")
        elif i % 5 == 2:
            session.capture_warning = missing_system_audio_warning(
                system_configured=True, system_samples=0,
                system_open_error="")
        elif i % 5 == 3:
            session.processing_error = (
                "The AI service did not answer after 3 attempts: Error code: "
                "429 - {'error': {'type': 'rate_limit_error', 'message': "
                "'This request would exceed the rate limit'}}")
        service.save(session)
        commitments.replace_session_commitments(session.session_id, [
            Commitment(
                commitment_id=f"c{i}", session_id=session.session_id,
                owner="Doe, Jane [NORTH AMERICA]", side="customer",
                description="Send the complete call volumes of the last two "
                            "years for every queue, by hour and by reason",
                quote="We will get you all of the call volumes.",
                timestamp_seconds=61.0, due_date_iso="2026-10-05",
                created_at=session.started_at.isoformat(),
                status="awaiting")])
    archive.mkdir()
    for path in sorted(recordings.glob("session_demo*.json"))[:44]:
        shutil.copy2(path, archive / path.name)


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
        long = os.environ.get("UI_HARNESS_LONG") == "1"
        if long:
            os.environ["SESSION_ARCHIVE_DIR"] = str(Path(tmp) / "archive")
        from _app_import import import_app
        app = import_app()
        if long:
            seed_long(Path(tmp) / "recordings", Path(tmp) / "archive")
        else:
            seed(Path(tmp) / "recordings")
        seed_briefing(Path(tmp) / "recordings")

        import uvicorn
        print(f"real backend on http://127.0.0.1:{port} (pid {os.getpid()})",
              flush=True)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
