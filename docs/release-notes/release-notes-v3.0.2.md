# v3.0.2: Midnight meetings and safer audio cleanup

## Install (macOS)

> v3.0.2 needs **a Mac with Apple Silicon (M1 or later)** and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_3.0.2_universal.zip`.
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
> ditto -x -k Meeting.Recorder_3.0.2_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_3.0.2_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## Update the Chrome extension

The extension goes to **1.26.1**. Download `chrome-extension.zip`, unzip it
over your extension folder, then press the reload arrow on the extension's
card in `chrome://extensions`. Recordings, settings and the Context Hub
connection carry over.

## Fixed

- **Meetings that cross midnight ended before they started.** The extension
  put the end on the day of the start, and the app then guessed 30 minutes.
  Such a meeting now ends the next day. An event of several days over New Year
  no longer ends a year early.
- **Meetings recorded on a phone had no audio.** This is about ones made with
  the Android companion, which is now removed (see below). They showed up under
  Sessions, but playing or processing one said the audio file was missing. The
  app now finds the phone's file beside the meeting. Processing makes a WAV of
  it, and the phone's file stays. Audio cleanup leaves it alone until the
  meeting was processed.
- **A folder shared by two computers** no longer loses the audio of meetings
  that the other one recorded, as long as the file is there.
- **Sessions noticed too late that audio had arrived or was cleaned up.** It
  now looks each time the list is loaded.
- **Deleting a meeting** also removes its copies in subfolders of the
  recordings folder. They kept it in the list.
- **Audio cleanup could delete a new recording's copy** from the client's
  folder. The copies there are named after the meeting, so meetings with
  exactly the same name share one file, and it was judged by the oldest of
  them. It now stays until the newest is due. The recording in the recordings
  folder was not affected.
- **A meeting picked from the calendar in the evening** was named with the
  next day's date.
- **Recordings started without a name** now have the time in their name. Two
  on one day had the same name, so the second one's files took the place of
  the first one's in a client's folder.
- **The sound and video decoder is replaced.** Its makers withdrew the version
  the app used, because it could damage memory while reading some sound files.
  The app installs the corrected one by itself the first time it starts with an
  internet connection. Until then it keeps working with the old one.

## New

- **Your own action items are assigned to you on the Context Hub.** The app
  compares the owner's name with your hub account. Someone else's action item
  still says whose it is and is assigned to nobody, because the hub sends an
  assignee a notice for each task. Tasks sent earlier stay as they are.

## Removed

- **The Android companion.** No current release included it, and Android does
  not let an app record the sound of a Teams or Zoom call. Meetings already
  recorded with it stay in your library and can be played and processed.
