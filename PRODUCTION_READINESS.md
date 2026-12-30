# Production Readiness Checklist

Meeting Recorder is moving from a personal tool to a paid product. This document tracks what needs to be true before charging customers, organized by category and severity.

**Severity legend**
- **P0** — Launch blocker. Don't take a single paying customer without this done.
- **P1** — Before paid GA. Can soft-launch to a friends-and-family alpha without it, but not bill customers.
- **P2** — Post-launch hygiene. Important but not urgent.

Status uses `[ ]` = not started, `[~]` = partly done, `[x]` = done. Last checked against the code at v2.92.3.

---

## 1. Distribution & code signing

- [ ] **P0 — macOS code signing + notarization.** Apple Developer ID Application certificate ($99/yr). Replaces the ad-hoc signature that `scripts/macos-sign.sh` makes in the release build. Removes the Gatekeeper "damaged" warning entirely; the user's first-launch flow becomes "double-click, click Open." Notarization gives Apple's malware-scanner approval — without it, the OS shows "developer cannot be verified" on every machine.
- [ ] **P0 — Windows EV codesigning certificate.** ~$300–500/yr. Avoids SmartScreen "unrecognized app" warnings that scare users. The MSI/NSIS installer needs to be signed with `signtool` after the Tauri build.
- [ ] **P0 — Remove the Gatekeeper-bypass instructions from release notes.** AGENTS.md mandates them today because the build is unsigned. Once signed+notarized, those instructions become misleading and the AGENTS.md block can come out.
- [~] **P1 — Signed updates.** On Windows the app runs an update only if its size and SHA-256 match what GitHub publishes for the latest release (`src-tauri/src/update.rs`). That trusts the GitHub account: a signature of our own does not exist yet, and Tauri's updater plugin, which would check one, is not used. Left: a long-lived signing key and its rotation procedure.
- [ ] **P2 — Linux distribution.** AppImage + DEB/RPM. Only matters if you have Linux customers; defer until demand exists.

## 2. Security

- [x] **P0 — Secret storage.** Decided: `config.env` stays the source of truth in plaintext, readable by its owner only (0600 on POSIX, the profile folder's ACL on Windows), with a keychain mirror. `Settings.save_to_env` says why. Worth another look once the app is signed, because the unsigned rebuilds are what made keychain entries unreadable.
- [x] **P0 — Provider address validation.** A base URL must be HTTPS, or HTTP on this computer or a private network, without credentials, and redirects are refused (`backend/utils/endpoint_guard.py`).
- [x] **P0 — File path validation.** Session ids are checked, and audio and screenshots are served only from the configured folders and only with the expected file types.
- [~] **P1 — Dependency vulnerability scan.** `dependency-audit.yml` runs `npm audit`, `pip-audit` and `cargo audit` on every PR and weekly, but only reports. Left: fail CI on HIGH or CRITICAL findings, and set up Dependabot.
- [ ] **P1 — `/security-review` skill against `main`.** Built into this Claude Code setup. Targeted second pass after `/ultrareview` covers the breadth.
- [x] **P1 — CSP for the Tauri WebView.** `connect-src` allows the local backend and `api.github.com` only (`src-tauri/tauri.conf.json`).
- [ ] **P2 — At-rest encryption for stored recordings.** Audio files + transcripts sit on disk unencrypted. OS-level disk encryption is the user's responsibility, but for sensitive verticals (legal, medical) you may want per-session encryption with a user-managed key.
- [ ] **P2 — Audit logging.** Who accessed what session and when. Not in scope today but customers in regulated industries will ask.

## 3. Licensing, auth, billing

- [ ] **P0 — License-key validation OR sign-in.** Nothing in the code today distinguishes a paying customer from a free one. Pick one:
  - **Offline license keys** (simplest): user pastes a key, app validates locally against a signed manifest. Cheap, no server. Easy to crack.
  - **Online auth** (sturdier): app calls a license server on launch + periodically. Detects sharing. Needs you to run a server + handle outages gracefully.
- [ ] **P0 — Billing integration.** Stripe or Paddle. Webhook handler updates license validity.
- [ ] **P1 — Trial-period mechanics.** N-day full-feature trial, then degrade to free tier (or block entirely). Needs the license layer above.
- [ ] **P1 — Tier enforcement.** If you plan tiers (free / pro / team), each tier's gates need to live somewhere checkable from the app. The simplest path is per-feature flags in the license manifest.

## 4. Operational

- [~] **P0 — Crash reporting.** Crashes are logged on the user's computer, and Export diagnostics makes a zip to send. Nothing is reported by itself: Sentry, Rollbar, or similar is left. Without it you won't know when a customer's app dies — they'll just stop using it and you won't know why.
- [x] **P0 — Hardened release process.** `release.yml` starts by comparing the tag with the versions in `tauri.conf.json`, `package.json` and `Cargo.toml`, and stops on a mismatch. Three releases (v2.7.5–2.7.7) had been tagged at the same stale commit.
- [ ] **P1 — Anonymized usage telemetry.** Opt-in. What features get used, where users drop off, recording lengths. Drives roadmap decisions. PostHog, Plausible, or similar privacy-respecting analytics.
- [ ] **P1 — Status page.** Even a static one. When the license server / Anthropic API / OpenRouter / whatever is down, customers need a place to check.
- [ ] **P1 — Incident response runbook.** What do you do when (a) the Anthropic key in your secret store gets leaked, (b) a customer reports a crash you can't reproduce, (c) a malicious update gets signed and pushed.
- [ ] **P2 — Backup / DR plan for the license server** (if you go online). Database backups, recovery time objective, etc.

## 5. Code quality

- [ ] **P0 — Run `/ultrareview` on `main`.** Built into this Claude Code setup, multi-agent cloud review. Catches architecture issues, dead code, performance pitfalls, bug risk across the whole branch. Triage findings before launch.
- [~] **P1 — ESLint clean.** CI fails on any ESLint error. `react-hooks/set-state-in-effect` is set to warn; its warnings are left to fix.
- [~] **P1 — Test coverage.** The backend tests fail in CI below the floor in `backend/.coveragerc` (74%; they cover 75%). Left: raise it to 80%, starting with `core/audio_capture.py` (59%) and `services/retention_service.py` (64%), and measure the front end.
- [x] **P1 — TypeScript `strict: true`.** On, with no `@ts-ignore` in `src/`.
- [~] **P2 — Rust `clippy` clean.** In the PR checks, which refuse new warnings. Five old ones are in the baseline.

## 6. Reliability

- [x] **P0 — Backend crash recovery.** Audio is written as it comes in. After a crash, the next start finds the unfinished files and rebuilds the recording, and the originals are deleted only once the result checks out (`backend/services/recovery_service.py` and its tests).
- [ ] **P0 — Long-meeting stress test.** 4-hour meetings hit the `hard_cap_hours` watchdog, but the live-transcription pipeline, the rolling-segment buffer for Co-Pilot (capped, see `live_transcriber.py`), and the post-stop processing have all been exercised on shorter calls. Run an 8-hour empty-room recording to surface any leaks or queue overflows.
- [~] **P1 — Stop-button reliability.** An immediate restart after Stop is tested (`test_overlapping_recordings.py`, `test_recording_lifecycle.py`). Left: network failure during processing, and the backend running out of memory during transcription.
- [ ] **P1 — Whisper / pyannote model integrity.** First-launch downloads ~200MB to the user's machine. Failures during the download leave the app in a broken state. Verify the retry + checksum logic.

## 7. UX polish

- [~] **P1 — Onboarding flow.** A first-launch tour and the in-app guide walk through both keys. Still needed for paid customers: an installer that brings its own Python, and a trial that works without a key.
- [~] **P1 — Error messages users can act on.** Many say what to do now. An audit of all HTTPException texts is left.
- [ ] **P2 — Accessibility audit.** WCAG AA at minimum. Keyboard nav, screen-reader labels on the Switch/Button primitives, focus management in dialogs.
- [ ] **P2 — i18n.** Hard-coded English copy everywhere today. Worth lifting into a strings file before any localization work, even if you only ship English at launch.

## 8. Documentation

- [ ] **P0 — Privacy policy.** What audio do you collect, where does it go, who has access. Legally required for paid product.
- [ ] **P0 — Terms of service / EULA.** Same.
- [~] **P1 — User-facing docs.** The in-app Usage Guide and the README are kept up to date, but customers will Google before installing. A docs site (Mintlify, Docusaurus, or just a few GitHub Pages markdown files) is table-stakes.
- [ ] **P1 — Refund / cancellation policy.**

## 9. Pre-launch checklist

Once everything above is done:

- [ ] Run `/ultrareview` + `/security-review` once more on `main`.
- [ ] Cut a release candidate (`v3.0.0-rc.1`). Don't tag from the working copy — push tag with explicit SHA per the diagnose-with-data rule in AGENTS.md.
- [ ] Hand the RC to 5–10 friendly customers for a week.
- [ ] Run the long-meeting stress test against the RC.
- [ ] Verify the auto-updater path from `v2.x.x` (current public) → `v3.0.0` works for every existing user.
- [ ] Roll out the production v3.0.0 release.
- [ ] Have Sentry / status page / billing webhooks all proven working before the first paid signup hits.

---

**Reviewer:** maintainer.
**Last updated:** see git log of this file.
