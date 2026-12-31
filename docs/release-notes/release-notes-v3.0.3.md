# v3.0.3: Same-named meetings keep separate files

## Install (macOS)

> v3.0.3 needs **a Mac with Apple Silicon (M1 or later), macOS 14 or later**
> and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_3.0.3_universal.zip`.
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
> ditto -x -k Meeting.Recorder_3.0.3_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_3.0.3_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

The Chrome extension stays at 1.26.1.

## Fixed

- **Meetings with the same name overwrote each other's files** in a client's
  folder. A call that is stopped and started again from the same calendar
  entry gets the same name, so the second transcript and summary took the
  place of the first. One of them now keeps the plain name, and the others have
  their start time added, as in
  `transcript_Acme weekly - 2026-12-30 0941.txt`. Each keeps the name it got,
  so deleting a meeting or moving it to another client doesn't change whose
  file is whose.

  Files that were overwritten before are put right by themselves after the
  update. Only files of meetings that share a name are touched. Nothing was
  ever lost in the app itself.

  Each computer keeps track of its own names. Two computers that export
  same-named meetings into one shared folder can still write over each
  other's files there.

## Changed

- **The app now asks for macOS 14 or later.** Two packages it needs, for
  reading audio and for running models, are only published for macOS 14 and
  later, so a new install on macOS 12 or 13 could not finish. The app said 12.
  A Mac still on macOS 12 or 13 can stay on v3.0.2.
