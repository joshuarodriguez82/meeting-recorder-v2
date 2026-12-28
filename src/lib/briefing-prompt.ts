/** The prompt for a scheduled Microsoft 365 Copilot briefing, to copy.
 *  What it writes can be imported on the Today page. */
export const BRIEFING_PROMPT = `☀️ DAILY MORNING BRIEFING
Act as my chief of staff. Prepare a briefing I can read in 5 minutes that tells me what I'd otherwise miss. Be direct, skip filler, and surface tensions or risks I should know about.

📬 INBOX — since my last sign-off
Review emails received since yesterday evening. For each item, decide: does this need me, today?

Needs my response today: list sender, subject, the specific ask (quote the sentence), suggested response angle, and deadline if stated.
Decisions awaiting me: anything where someone is blocked on my input. Name what they need and by when.
FYI but important: changes in scope, status, or stakeholder sentiment on projects I own — even if no action is requested.
Threads that escalated overnight: conversations where tone shifted, new people were added, or leadership was looped in.
Skip newsletters, calendar invites, automated alerts, and anything I'm only CC'd on unless it changes a project I lead.

📅 TODAY'S AGENDA
For each accepted meeting on my calendar today, in chronological order:

Meeting + time + attendees (flag if anyone senior or external is new to the recurring meeting).
Why this meeting exists: the actual decision or outcome it's meant to produce — not the agenda title.
My role: am I driving, contributing, or listening? If unclear from prior threads, say so.
Pre-read: the 1–2 most relevant recent docs, emails, or chat threads I should review beforehand.
What's changed since we last met (for recurring meetings): new commitments, blockers, or status shifts I should walk in knowing.
Open questions or risks I should raise.

Also flag: any back-to-back stretches with no prep buffer, and any meeting where I haven't responded to a pre-read request.

🎯 TOP PRIORITY TODAY
Based on deadlines, stakeholder pressure, and what's blocking others, what is the single most important thing I should move forward today? Justify it in 2–3 sentences referencing specific signals from my inbox or calendar — not generic productivity advice. If there's a credible second candidate, name it and explain the tradeoff.`;
