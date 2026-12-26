# v2.92.0: safer recordings, tighter security, and edits that stay

## Install (macOS)

> v2.92.0 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.92.0_universal.zip`.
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
> unzip -o Meeting.Recorder_2.92.0_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.92.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## Update the Chrome extension too

**The extension goes to 1.26.0.** Download `chrome-extension.zip` from
the release and reload it at `chrome://extensions`.

## After updating

- **AI server on your network.** A Base URL that starts with `http://` and
  uses a host name of another computer is refused now, and AI features
  stay off until it is changed. Use that computer's IP address or
  `https://`. Diagnostics names the reason. Servers on this computer are
  not affected.
- **Changing the Context Hub or portal address** asks for its token again.
- **Context Hub.** Disconnecting and connecting again right after the
  update can send meetings from 2.91 a second time.
- **Reprocessing.** The first reprocess of each older meeting calls the AI
  again, because the check for "nothing changed" now includes the
  template and the model.
- **During a call,** questions about the call go to the Live Co-Pilot's
  provider.

## Recording

- The microphone and system-audio captures are deleted only after the
  finished recording was opened and its length checked. A crash or a full
  disk while saving could leave an empty file and no captures.
- Recovery after a crash leaves alone what is still being recorded or
  saved.
- Two quick starts no longer open the devices twice, and a late automatic
  stop can't end the next meeting.
- Auto-record retries a failed start for five minutes and says why.
- System audio that drops out on Windows raises the warning. It is not
  reopened by itself there.
- The live transcript keeps both sides of the call in step, and one
  failed chunk no longer ends it.
- macOS: the calendar permission question can be answered at any time,
  and works on macOS 12 and 13.

## Edits stay

- A client, name or note set while a meeting is recorded, transcribed or
  summarized is no longer overwritten when that ends.
- A meeting deleted while it is processed stays deleted.
- A slow cloud drive no longer holds up the live transcript or the Stop
  button.
- The record form shows the running meeting's own details. The previous
  meeting's client could end up on the next one.
- "Meeting starting soon" alerts appear.

## Speakers and the Live Co-Pilot

- Confirming a voice refines its saved profile. The first confirmation
  used to replace it.
- A known voice that is not on the invite no longer gets an invited
  person's name.
- Suggestions from one call stay off the next call's board, and the model
  is not called while nobody speaks.
- The Live Co-Pilot works with only a live provider set up.
- A failed run no longer empties a meeting's commitments. "By Friday"
  counts from the meeting's date, and long meetings are read to the end.
- Transcription falls back to the CPU when the graphics card fails.

## Context Hub and Settings

- **Send past meetings** no longer sends the whole library again once
  there are more than 500 meetings.
- A meeting moved to another client is sent to that client's project.
  Renaming a client keeps its project.
- The Live Co-Pilot, the recap and the prep brief use what the hub knows
  about the client's project.
- An AI assistant connected to the app finds a client's documents whatever
  the case of the client's name.
- What was typed in the Context Hub card is kept when another tab is
  opened.
- Saving Settings during a call leaves the running services alone.

## Security

- The Windows updater runs an installer only if its size and checksum
  match the published release.
- API keys and tokens are sent only to the address they were entered for,
  and never along a redirect.
- A setting can't add other settings to the configuration file, and
  secret files are readable by their owner only.
- A synced session file can't choose what the app opens, plays, sends to
  the AI or deletes.
- Errors show their reason instead of "Failed to fetch".

## Chrome extension 1.26.0

- **Capture now** in the options follows the capture to its end, and
  **Test connection** fails when the token is wrong.
- A new refresh interval applies at once, and a skipped duplicate no
  longer blocks the refreshes after it.
