# Security

This document describes the security model as built, so you can review it
against the code rather than take it on faith. File paths are given for
every claim.

## Reporting

Open a GitHub issue for anything that is not sensitive. For anything that
is — a credential leak, an exploitable endpoint — use GitHub's private
vulnerability reporting on this repo instead of a public issue.

## Threat model

This is a **local desktop app**. The backend is a FastAPI process bound to
`127.0.0.1` only (`backend/server.py`, bottom of file). The threats it
defends against:

1. **Other local processes and browser tabs.** Binding to localhost does
   not keep out the user's own browser — any web page can send requests
   to `http://127.0.0.1:*`. Defenses: a mandatory bearer token on every
   non-exempt request, and CORS limited to the app's own origins and to
   browser extensions (`_ALLOWED_ORIGINS` and `_ALLOWED_ORIGIN_REGEX` in
   `backend/server.py`). An extension still needs the token. `/health` and
   the browser's `OPTIONS` preflight are the only requests without one.
2. **Credential theft from disk.** LLM API keys are in `config.env` in
   plain text, in a file only its owner can read (0600 on macOS and Linux,
   the profile folder's ACL on Windows), with a copy in the OS keychain —
   `Settings.save_to_env` in `backend/config/settings.py` says why the file
   stays the lasting copy. This keeps other accounts out; it does not
   protect against a program that runs as you. The AI Context Hub token is
   keychain-only and deliberately does **not** roam between machines even
   though the rest of the hub binding does
   (`backend/services/hub_push_service.py`).
3. **Leakage through shareable artifacts.** Diagnostics bundles redact
   settings through an allow-list (anything matching
   key/token/secret/password is dropped — `backend/utils/diagnostics_bundle.py`),
   and the auth token is scrubbed from access-log lines before they reach
   `backend.log` (`backend/utils/access_log_redaction.py`).
4. **Files that came from another computer.** Session files sync through
   cloud folders, so a path in one is not trusted: audio and screenshots
   are opened only inside the configured folders
   (`_resolve_within_scan_roots` in `backend/server.py`,
   `_may_open_audio` in `backend/services/session_service.py`).
5. **Addresses that lead elsewhere.** An AI provider or hub address must be
   HTTPS, or on this computer or the local network where that is allowed,
   and redirects are refused, so a key is not passed on to another server
   (`backend/utils/endpoint_guard.py`, `backend/services/hub_push_service.py`).

## What leaves the computer

| What | Where to | When |
| --- | --- | --- |
| Transcript text, notes, screenshots, the meeting's name, attendees and agenda, excerpts of Knowledge Folder documents, and the Outlook and Teams text captured for Today | the AI provider you chose | summaries, extraction, Q&A, prep briefs, Live Co-Pilot, Today. Nothing leaves with a local provider |
| Meeting title, client and project names, times, summary, decisions, open questions, open action items, names of attendees | the AI Context Hub | only if you connect one. No transcripts or audio, and no attendee's email address; an address written in a summary or action item goes with it |
| What an MCP tool returns | the model your AI assistant uses | when the assistant calls the tool |
| Finished text | the Cloud Mirror or a client's Designated Folder, if you set one | after processing |
| The whole session file (transcript, notes, attendees, results), its search index and done-marks | the Session Archive, if you set one | after processing |
| No meeting content. HuggingFace gets your token | GitHub, HuggingFace, PyPI | update checks, model and package downloads |

The app sends audio to no online service, and has no telemetry of its own.

## The backend auth token

- Generated once from the OS CSPRNG (32 bytes, hex) and persisted so the
  Chrome extension's saved copy survives app restarts —
  `src-tauri/src/lib.rs::generate_backend_token`.
- Checked with constant-time comparison on every request; the middleware
  fails **closed** when the token env var is missing
  (`backend/routers/auth.py::require_backend_token`).
- Two presentation channels: `Authorization: Bearer` (normal), and
  `?token=` for the four GET routes that EventSource, `<audio>` and `<img>`
  load without headers: the live transcript stream, session audio and the
  two screenshot routes. The query channel is why access-log redaction
  exists.
- `MEETING_RECORDER_AUTH_DISABLED=1` disables auth entirely. It is a
  development escape hatch for running `python server.py` standalone.
  Never set it on a machine that records real meetings.

## The Chrome extension

`chrome-extension/` requests the `debugger` permission. That is the most
powerful permission in the manifest and it deserves suspicion, so here is
its exact use: during a calendar capture, the extension attaches the
Chrome DevTools protocol to its own capture tab to read network response
bodies that Outlook's service worker fetches (invisible to page-level
interception). It attaches at capture start and detaches in a `finally`
(`chrome-extension/background.js`, `DebuggerHarvest`). It attaches to that
tab and to Outlook's own workers, not to arbitrary tabs, and captured data goes only to the local backend over
localhost with the user-pasted token.

## The MCP server

`mcp-server/` gives AI assistants on this computer read-only tools. It has
no tool that changes or deletes anything, and its client can only call a
fixed list of endpoints. It uses the same token as the app, though, and a
program that reads the token file itself is not limited to that list.

## The Tauri shell

Capabilities are minimal (`src-tauri/capabilities/default.json`): no shell
plugin and no filesystem plugin, only file dialogs and notifications;
outbound HTTP from the webview is limited to
`api.github.com` (update check). The webview CSP is strict
(`src-tauri/tauri.conf.json`) — `script-src 'self'`, no frames, no
external hosts.

On Windows the in-app updater accepts only an installer that is part of
this repository's latest GitHub release, and runs it only if size and
SHA-256 match what GitHub publishes (`src-tauri/src/update.rs`). On a Mac
it opens the download in the browser.

## CI gates

Every PR runs (`.github/workflows/security-scan.yml`,
`dependency-audit.yml`):

- **bandit** (Python SAST), **semgrep** (JS/TS + cross-language),
  **cargo clippy** — each gated on a committed baseline: pre-existing
  findings stay visible, **new** findings fail the build.
- **pip-audit / npm audit / cargo audit** — dependency CVE scans, weekly
  and on every PR. These report; they do not fail the build.
- **personal-data deny-list** — this repo is public and must contain no
  real person, customer, or meeting data. The deny-list is salted hashes,
  not plaintext (`scripts/ci/personal-data-terms.json`), so the list
  itself does not republish what it blocks. See `AGENTS.md` for the
  policy and the incident that created it.

The versions of bandit and semgrep are pinned; baseline refreshes are deliberate,
reviewable commits (`docs/ci-security-and-ai-review.md`).

## Known limitations

Honesty section — these are accepted, not unknown:

- **Unsigned builds.** The macOS app is not notarized (Gatekeeper bypass
  documented in every release note) and the Windows installer is
  unsigned. Signing is on the roadmap; until then, verify the SHA-256
  digests GitHub publishes per release asset.
- **API keys are in plain text** in a file only your account can read. See
  the threat model above.
- **Recordings are not encrypted** by the app. Turn on FileVault or
  BitLocker.
- **The token authorizes everything.** There is one token and every
  endpoint trusts it equally; there are no per-scope permissions. Anyone
  who has it (or local malware that reads the extension's
  `chrome.storage`) can do what the app can do.
- **Git history predates the 2026-08 scrub.** The working tree is clean
  and CI keeps it that way, but history from before the scrub is what it
  is. Treat old commits accordingly.
