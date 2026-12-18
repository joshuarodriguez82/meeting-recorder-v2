# v2.90.0: Connect Context Hub from the app, no duplicate hub tasks

## Install (macOS)

> v2.90.0 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.90.0_universal.zip`.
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
> unzip -o Meeting.Recorder_2.90.0_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.90.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.25.0**.

## Connect a client or project to AI Context Hub

2.89.0 added the hub sync but no way to switch it on in the app. It now
has its own screen.

- On **Clients**, pick a client (and a project, if you want just that
  project), then **Connect Context Hub…**, next to the portal button.
- Enter the hub address, your personal workspace ID, the hub project ID
  and a personal access token from the hub's settings. Pasting a JSON
  block with the same four values also works.
- The token is stored in your computer's keychain and never shown
  again. Only personal hub workspaces are accepted.
- After each meeting is processed, its summary, open action items and
  decisions go to that hub project, and Prep Brief and Live Co-Pilot
  read the project's context. The transcript never leaves your computer.
- **Send past meetings** sends the meetings you have already processed
  for that client or project.
- The dialog shows how many meetings have been sent, the last push and
  its result, and says so if the hub rejected the token or this computer
  does not have it yet.

## No duplicate tasks on the hub

- Each meeting, action item and decision goes to the hub **once**.
  Syncing again, or sending past meetings twice, adds nothing new.
- A **re-processed meeting** sends only the action items and decisions
  it added. Before, it was skipped entirely, so those never arrived.
- An item that only moved in the list, or got a new owner or due date,
  is not sent again.
- Meetings already sent by 2.89.0 are recognised, so nothing is sent
  twice after you update.

## Safer hub connection

- A look-alike hub address (for example one that starts with
  `localhost` but points elsewhere) is refused, and the hub token is
  never sent along a redirect.
- Text pulled from the hub into Prep Brief and Live Co-Pilot is marked
  as reference material, so it cannot pose as instructions.
- A damaged hub connections file no longer blocks connecting or
  disconnecting: it is set aside and you can connect again.

## Live transcript

- A clear voice match is no longer dropped to **Them** just because the
  previous speaker also scored close.
- Starting a new recording right after stopping one no longer mixes the
  two meetings' speaker counts in the log.
- On a meeting with a large invite, the live speaker limit follows the
  invite up to 10.

## Recordings

- A temporary system-audio file from a recording that is still running
  is left alone by the crash-recovery check, like the other live
  recording files since 2.89.0.
