# v2.89.0: Fewer phantom speakers, system audio that recovers, safer settings

## Install (macOS)

> v2.89.0 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.89.0_universal.zip`.
>
> Still unsigned for Gatekeeper purposes. First launch needs the
> Gatekeeper bypass. Pick whichever path you prefer:
>
> **Path A: System Settings (no Terminal).** Double-click the `.zip`
> in Finder (Archive Utility auto-extracts to `Meeting Recorder.app`),
> drag the `.app` to `/Applications`, double-click, dismiss the
> "damaged" warning, then **System Settings → Privacy & Security →
> Open Anyway**, double-click again, click Open.
>
> **Path B: Terminal.**
> ```sh
> cd ~/Downloads
> unzip -o Meeting.Recorder_2.89.0_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.89.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.25.0**.

## Live transcript: fewer phantom speakers and wrong names

Live transcription could split one person on the far end into several
"Speaker N" labels, and put the wrong person's name on a line. The live
speaker tracker now holds back when it is unsure:

- **A new speaker needs two clips.** One noisy clip no longer creates a
  new person. Until a second matching clip arrives, the line shows as
  **Them**.
- **Unsure lines say "Them".** A line that could belong to more than one
  person, or a new voice once the meeting is full, is left as **Them**
  instead of being given the nearest guess.
- **Quick back-and-forth is not merged.** A longer chunk where two people
  traded words is left as **Them** instead of being given one name.
- **Names come from the invite.** A saved voice profile only names a line
  if that person is on the meeting invite, and only when it clearly beats
  the next closest profile.
- **The speaker count follows the invite.** With an invite, the live
  view allows one more speaker than the attendee count. Without one, the
  limit is 6 (was 10).
- **Imported audio files** recorded at 44.1 or 48 kHz are now matched
  against your saved voices correctly.

The full speaker pass after the call is unchanged and still has the
final word on who said what.

## macOS: recordings keep the other side when system audio drops

On a Mac, macOS can stop the system audio stream part-way through a
call. Before this release the app did not notice: your microphone kept
recording, but everyone else went missing for the rest of the call, with
no warning.

- The app now notices when macOS stops the stream, or when no system
  audio has arrived for 10 seconds, and **reopens it automatically**. It
  keeps trying for as long as you are recording.
- The missing stretch is filled with silence, so the rest of the
  recording stays in step with your microphone.
- If it cannot reopen, the **"only your microphone is being recorded"**
  banner shows, so you can act during the call.
- A meeting that lost 30 seconds or more of the other side carries a
  warning, and the summary is told that stretch only has your side.

## A recording in progress can no longer be deleted by a second copy of the app

When the app starts, it looks for recordings left behind by a crash and
recovers them. A second copy of the backend starting on the same Mac or
PC (for example a developer test run) could treat a recording that was
still running as a leftover and remove its audio. Recordings written to
in the last two minutes are now left alone, and a second look runs
shortly after startup so a genuine leftover is still recovered.

## Safer AI provider settings

- **Base URLs are checked when you save.** The AI provider and Live
  Co-Pilot Base URLs must use `https://`, or plain `http://` to this
  computer or to a private network address (so a local Ollama, LM Studio
  or vLLM server keeps working). A malformed address is refused with a
  message naming the field, and nothing is saved.
- **Your API key only goes where you saved it.** Listing the available
  models sends your stored key only to the address it was saved for, and
  the request does not follow redirects.
- **Settings files are private to your account.** On macOS and Linux,
  `config.env` (your API keys) and the app's local access token file are
  now readable only by your own account. Existing files are tightened the
  first time the app loads them. Windows is unchanged: both files already
  sit in your user profile.

## Context Hub sync (groundwork)

The backend can now push a processed meeting's summary, open action items
and decisions to an AI Context Hub project, and read that project's
context into Prep Brief and Live Co-Pilot. Raw transcripts are never
sent. It only binds to personal hub workspaces.

There is no setup screen for it in the app yet, so it stays off unless a
project is bound through the local API. A Settings page for it is
planned for a later release.

## Under the hood

- The backend's single 12,000-line server file has been split into one
  module per area. No routes, responses or behaviours changed; the route
  table and API schema were checked identical before and after every
  step.
- CI builds the macOS app on GitHub's `macos-15` runners. This is the
  first release built there.
