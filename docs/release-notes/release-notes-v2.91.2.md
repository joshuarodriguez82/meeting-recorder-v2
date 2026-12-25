# v2.91.2: finished meetings are no longer deleted after audio clean-up

## Install (macOS)

> v2.91.2 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.91.2_universal.zip`.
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
> unzip -o Meeting.Recorder_2.91.2_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.91.2_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.25.0**.

## Update before the next launch of an older version

Everyone should install this version. It matters most if you:

- have automatic audio clean-up turned on, or have used **Clean up now**
- deleted recordings (`.wav` files) by hand
- moved the recordings folder, or share it with another computer

Copy the `session_*.json` files from the recordings folder to another
folder first: opening an older version once more can still delete
meetings.

## What was wrong

- Automatic audio clean-up deletes the sound of a finished meeting after
  some days (7 by default) and is meant to keep its transcript and
  summary.
- At launch, the app also clears the empty rows that a failed recording
  leaves behind, once they are 14 days old. It recognised them only by
  their missing audio file.
- So a finished meeting whose audio had been cleaned up was taken for an
  empty row, and its transcript, summary and action items were deleted at
  the next launch. The **Delete ghost sessions** button in Settings did
  the same without the 14 days.

Audio clean-up is off by default. Two other cases were affected without
it, and these could lose the audio as well:

- meetings from before the recordings folder was moved, or from another
  computer that shares it
- a recording cut short by a crash, when the app was next opened 14 days
  or more later: clearing the row could delete the recording while it was
  being recovered

## What changed

- A session is cleared only when it has no audio **and** nothing in it:
  no transcript, summary, notes, screenshots, extracted items or recorded
  length, no file beside it with something in it, and no raw recording
  still waiting to be recovered. The button in Settings follows the same
  rule and says so.
- Each session is checked again at the moment it is deleted.
- At launch, recovering a cut-off recording now finishes before old empty
  rows are cleared.
- A sync client's conflict copy of a session no longer causes the
  original to be deleted.
- Sessions recorded into another folder path are left alone, by the
  button too. If two computers record into the same shared folder under
  the same path, let both finish syncing before opening the app after a
  long break or using the button.

## Looking for a meeting that is already gone

- **Exported text files.** If the client had a Designated Folder, or a
  cloud mirror folder is set, the transcript, summary and action items
  were also saved there as text files named after the meeting. Those were
  not deleted.
- **Session Archive folder**, if one is set in Settings: it holds a copy
  of each processed session.
- **The trash of a synced folder** (Google Drive, OneDrive, iCloud), which
  usually keeps deleted files for about 30 days, and **Time Machine** or
  another backup of the recordings folder.
