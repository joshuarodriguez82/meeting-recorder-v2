# v2.92.1: complete meeting records on the Context Hub, with names

## Install (macOS)

> v2.92.1 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.92.1_universal.zip`.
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
> ditto -x -k Meeting.Recorder_2.92.1_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_2.92.1_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.26.0**.

## If you use the Context Hub

**Click Send past meetings once after updating** (Settings, AI Context
Hub). It corrects the records that are already there. Records that were
edited or deleted on the hub are left as they are.

## New

- **Speakers without a name.** Settings, AI Context Hub lists the meetings
  whose speakers are still called "SPEAKER_03", with a button to name them.
  **Send past meetings** warns about them first, and an open meeting says so
  at the top. A new meeting is still sent as soon as it is processed; name
  its speakers afterwards and its record is corrected. Tasks that were sent
  already keep the wording they had.
- **Attendees.** The record says who was there: the speakers with a name, and
  the others on the invite, marked "invited". Names only, never an email
  address, and no meeting rooms.
- **Meetings that were not sent.** A meeting without a client stays off the
  hub. The same card lists them, and a client can be assigned right there.
- **Calmer tasks.** An action item arrives in the hub's backlog, for you to
  take up, instead of "up next". Its title is at most 80 characters, with the
  full text in the description, and it links to the meeting's record.
- **Changes follow.** A new title or project, or merged speakers, corrects
  the record as well.
- **Summaries keep to the work.** New summaries leave out small talk, personal
  matters and audio trouble, whatever template is used. An older meeting
  gets this when it is processed again.

## Fixed

- **Plain text.** Headings and names arrived with stray symbols, such as
  `*Date:** Monday`.
- **Whole summaries.** A summary ended at its 30th line, which is the most
  the hub takes, and a paragraph at 500 characters. Lines are joined or split
  now so that it fits. When a very long one still does not, its last line
  says how many are missing.
- **The right time.** Local times were sent as UTC, so meetings were filed
  some hours off.
- **No second record.** Sending a meeting again after it was reprocessed
  added another record. It corrects the first one now. The same goes for a
  meeting whose first sending was cut off by the network.
- **Long decisions.** The hub refused a decision whose title was over 120
  characters. It is sent with a shorter title now, and the full text below it.
- **A cut-off recording is not called ready.** If saving leaves only a part of
  the recording, the meeting says so, and the app puts it together again from
  the raw audio when it next starts. Process it by hand after that.
- **Calendar on the Mac.** Choosing "Add Events Only" no longer leaves the app
  waiting for an answer.

In a client project with more than 100 meeting records, only the newest 100
can be corrected.
