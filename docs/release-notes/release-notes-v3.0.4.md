# v3.0.4: Sending to the Context Hub again makes no doubles

## Install (macOS)

> v3.0.4 needs **a Mac with Apple Silicon (M1 or later), macOS 14 or later**
> and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_3.0.4_universal.zip`.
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
> ditto -x -k Meeting.Recorder_3.0.4_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_3.0.4_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

The Chrome extension stays at 1.26.1.

## Fixed

- **Meetings and tasks could be doubled on the AI Context Hub** when the app
  no longer knew what it had sent: on a second computer, or after its notes
  in the recordings folder were lost. Each meeting and task now goes with an
  id of its own, and the hub adds nothing when it has that id already.

  Meetings sent by earlier versions have no such id. Before a meeting goes
  for what looks like the first time, the app therefore looks for it on the
  hub, and for those of its actions that the record there doesn't list.

- **A change that stays out is now reported.** A record that was changed on
  the hub is left as it is. The app said nothing about that. Now **Send past
  meetings** lists the meeting with the reason, and after a single meeting the
  reason is in Settings, AI Context Hub, until the next one is sent.

- After a lost connection, a task is sent again right away. Before, the app
  first had to read through all tasks of the client's project, and the task
  waited when that failed.

The ids are made from the meeting's number in the app and hold nothing of what
was said.

## Good to know

Where the app's notes of what it sent are gone, it can't tell its own earlier
correction of a record from an edit by a person. It then leaves the record as
it is and says so. A meeting or task that was deleted on the hub is sent again
in that case, and so is a task from an earlier version whose title was changed
there.

A meeting that is processed again can come out with its actions worded
differently. Those are new tasks, as before.
