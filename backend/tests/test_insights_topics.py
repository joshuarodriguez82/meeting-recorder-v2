"""Recurring topics are what meetings talk about, not how a summary is
laid out."""

from services.insights_service import _extract_topics

SUMMARY = """## Overview
The team agreed the order of the two waves.

## Key Points
- Reporting stays on Contact Lens until wave two is live.
- Salesforce goes first.
### Next Steps
"""


def test_headings_are_no_topics():
    topics = _extract_topics(SUMMARY)
    assert not [t for t in topics if "Overview" in t or "Key Points" in t
                or "Next Steps" in t]
    assert "Contact Lens" in topics and "Salesforce" in topics


def test_a_topic_ends_with_its_line():
    assert _extract_topics("- Amazon Connect\n- Contact Lens") == [
        "Amazon Connect", "Contact Lens"]
    assert _extract_topics("met with Globex\nReporting is late") == [
        "Globex", "Reporting"]
