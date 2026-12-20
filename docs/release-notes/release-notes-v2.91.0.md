# v2.91.0: Set up Context Hub once, in Settings

## Install (macOS)

> v2.91.0 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.91.0_universal.zip`.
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
> unzip -o Meeting.Recorder_2.91.0_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.91.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.25.0**.

## Context Hub: one setup for every client

2.90.0 asked for the hub address, workspace, project and token on every
client. That is now a single card in Settings.

- Open **Settings → Integrations → AI Context Hub**.
- Enter the **hub address** and a **personal access token** (in the hub:
  Connect AIs, Advanced: access tokens), then **Connect**.
- **Workspace ID** is optional. Leave it blank and the app uses your
  personal workspace. Shared workspaces are still refused, because
  meeting outcomes carry names and quoted points.
- The token is stored in your computer's keychain and never shown again.
  Leave the field blank on a later save to keep it.

## Each client gets its own hub project

- A meeting for a client goes to the hub project **named after that
  client**. If you already have an active project with that name, it is
  used; otherwise the app creates it the first time one of that client's
  meetings is sent.
- The card lists each client and its hub project.
- A recorder project (for example "Phase 2") is named in the meeting
  record's title and in each task's description.
- Meetings **without a client** are not sent.
- **Send past meetings** sends every processed meeting for every client.
  Nothing already on the hub is sent again.
- Prep Brief and Live Co-Pilot read the client's hub project. They never
  create one.

## Coming from 2.90.0

- The **Connect Context Hub** button on the Clients screen is gone.
- If you connected a client there, saving the new Settings card takes
  it over: that client keeps its hub project, and meetings already sent
  are not sent again.

## Known gaps

- Not yet tried against a real hub from the app: the first Connect and
  the first sent meeting are that check.
- macOS system-audio reopen (2.89.0) still awaits a real-Mac check.
