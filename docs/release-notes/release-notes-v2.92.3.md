# v2.92.3: Context Hub sends each thing once

## Install (macOS)

> v2.92.3 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.92.3_universal.zip`.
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
> ditto -x -k Meeting.Recorder_2.92.3_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_2.92.3_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.26.0**.

## If you use the Context Hub

**Decisions are no longer saved as separate memories.** They are part of
each meeting's record, now with the reason. Memories saved by earlier
versions stay on the hub until someone removes them. The app never deletes
anything on the hub.

A meeting with a decision that has a reason is corrected once, the next time
it is sent. That makes no second record and no second task.

If you have not done this after 2.92.2: 2.92.0 and 2.92.1 could create a
second project for a client that already had one, and send its meetings and
tasks there again. It could happen with more than 25 projects in the
workspace.

1. **Click Send past meetings once** (Settings, AI Context Hub). Each client
   goes back to its first project, and meetings that only reached the second
   one are sent to the first, with their tasks. What a project has already
   is not sent again.
2. **When that is done, check on the hub that the first project has the
   client's meetings, then delete the second one there.** Notes, edits and
   finished tasks in the second project are not moved. If the client did not
   go back, for example because its first project is paused or archived, keep
   the second.

## Fixed

- **No second task after a lost answer.** When the hub made a task and its
  answer did not arrive, the next send made it again. The app now looks for
  such a task first. When it cannot tell whether the task is there, it does
  not make one, says so under Last result, and looks again with the next
  send. The action item is in the meeting's record either way.
- **Clients with more than 100 meetings.** A change to an older meeting now
  reaches its record. A record that was never confirmed is no longer made a
  second time.
- **More than 20 action items, decisions or open questions.** The record now
  says how many more are in Meeting Recorder.

## Known limits

- With more than 100 meetings for a client, an older meeting is not
  corrected when the app does not know its record's id, or when the answer to
  an earlier correction of it was lost. Under Last result it says "not
  corrected yet".
- Only the first 20 action items of a meeting become tasks.
- A meeting moved to another client is sent to that client's project. What
  the first client's project already has stays there until you delete it.
- Meetings still waiting to be sent when you quit the app are not sent on the
  next start. Click Send past meetings.
