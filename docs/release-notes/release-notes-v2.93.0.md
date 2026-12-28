# v2.93.0: See how a Context Hub send is going

## Install (macOS)

> v2.93.0 needs **a Mac with Apple Silicon (M1 or later)** and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.93.0_universal.zip`.
>
> Still unsigned for Gatekeeper purposes. First launch needs the
> Gatekeeper bypass. Pick whichever path you prefer:
>
> **Path A: System Settings (no Terminal).** Double-click the `.zip`
> in Finder (Archive Utility auto-extracts to `Meeting Recorder.app`),
> drag the `.app` to `/Applications` (when updating, quit the app first
> and choose **Replace**), double-click, dismiss the
> "damaged" warning, then **System Settings → Privacy & Security →
> Open Anyway**, double-click again, click Open.
>
> **Path B: Terminal.**
> ```sh
> cd ~/Downloads
> osascript -e 'quit app "Meeting Recorder"'
> rm -rf "/Applications/Meeting Recorder.app"
> ditto -x -k Meeting.Recorder_2.93.0_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_2.93.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.26.0**.

## If you use the Context Hub

**Click Send past meetings once** (Settings, Templates & Integrations, AI
Context Hub). Meetings with a long summary were never sent, or never
corrected, before this version. Now they are.

## New

- **Progress for Send past meetings.** The card shows how many meetings are
  done, which ones did not arrive and why, and when the send has finished.

## Fixed

- **Meetings with a long summary reach the hub.** The hub refuses a record
  over 8,192 bytes, and the app only noted that in its log. It now shortens
  the record until it fits, and the record shows that something was left out.
  The whole text stays in Meeting Recorder, and tasks keep theirs.

## Removed

- **The SA Tools Portal.** The Context Hub is now the only place meetings are
  sent to. The portal's settings and buttons are gone, and so is the assistant
  tool `get_portal_binding`. Edit tokens the app had saved for the portal are
  removed from the keychain when it starts.
- **Engagement register files.** The app no longer writes
  `engagement_….register.json` into the recordings folder. Only the portal
  used them. The ones already there stay; you can delete them. The Engagements
  view and its Excel export work as before.

## Guides

The in-app guide and the documents in the repository were checked against the
app. The corrections that may matter to you:

- **Keep the Recordings Folder on a local disk.** The guide used to suggest a
  cloud folder to share meetings between computers. That can stall a
  recording. Use **Session Archive** for it (Settings, Setup).
- **API keys** are in a settings file that only your account can read, with a
  copy in the keychain. The guide said they were in the keychain only.
- **What leaves the computer.** The app said that transcripts never do. Their
  text goes to the AI provider you choose, for summaries and answers, unless
  that provider is a local one. `SECURITY.md` has the whole list.
- **System audio** needs no extra driver on Windows or on macOS 13 and later.

## Known limits

- Only the first 20 action items of a meeting become tasks.
- A meeting moved to another client is sent to that client's project. What
  the first client's project already has stays there until you delete it.
- Meetings still waiting to be sent when you quit the app are not sent on the
  next start. Click Send past meetings.
- Meetings recorded with the Android companion are listed, but their audio is
  not found. Import the `.m4a` with Import Recording.
