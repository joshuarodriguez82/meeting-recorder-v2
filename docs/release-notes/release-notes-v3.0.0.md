# v3.0.0: A new interface

## Install (macOS)

> v3.0.0 needs **a Mac with Apple Silicon (M1 or later)** and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_3.0.0_universal.zip`.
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
> ditto -x -k Meeting.Recorder_3.0.0_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_3.0.0_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

The Chrome extension stays at **1.26.0**. Recordings, settings and the Context
Hub connection carry over. There is nothing to set up again.

## New look, same features

Every page is rebuilt with [Cloudscape](https://cloudscape.design), in light
and dark.

- **Meetings open beside the page** instead of over it. Close one and you are
  back where you were.
- **Every list has a find box, sorting and pages.** The page size is
  remembered for each table.
- **Recording** shows the levels, the live transcript and the Co-Pilot side by
  side. Stop is always in reach at the top.
- **Each client has its own page,** with meetings, open actions, decisions,
  projects and folders.
- **Follow-Ups and Commitments** open an item beside the list. Commitments can
  show only what is overdue.
- **Engagements** also lists defects, which were only in the Excel export.
- **Knowledge Base** answers link to the meetings they come from.
- **Settings** has one page for each subject, and says when there are changes
  to save.
- **The usage guide** is new, with a find box and links to the right page. The
  first-launch tour is shorter.

The five colour themes are gone. Light, dark and the system's own setting stay.

## Fixed

- Renaming or deleting a project always failed.
- Adding a client that already exists cleared its designated folder.
- Processing a meeting again put commitments marked delivered or dismissed
  back to awaiting.
- Due dates of commitments showed one day early west of London.
- Insights counted headings of a summary, such as "Key Points", as topics.
- A typed Prep Brief left out meetings whose client is spelled with other
  capitals.
- Call notes typed just as a recording ends stay with that meeting. They could
  go to the next one.

## Good to know

- **Auto-record** starts for every timed meeting on your calendar, with or
  without a join link, and has done so before. The guide used to leave that
  out. To skip some, choose **Never auto-record** on a meeting, or add words to
  skip in Settings.
- **The Chrome extension** also reads the focused inbox and Teams chats, for
  the Today page. Your AI service writes that page from them.

## Known limits

- Only the first 20 action items of a meeting become tasks.
- A meeting moved to another client is sent to that client's project. What
  the first client's project already has stays there until you delete it.
- Meetings still waiting to be sent when you quit the app are not sent on the
  next start. Click Send past meetings.
- Meetings recorded with the Android companion are listed, but their audio is
  not found. Import the `.m4a` with **Import** on Sessions.
