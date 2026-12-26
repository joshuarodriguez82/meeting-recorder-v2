# v2.92.2: no second Context Hub project for a client

## Install (macOS)

> v2.92.2 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.92.2_universal.zip`.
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
> ditto -x -k Meeting.Recorder_2.92.2_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_2.92.2_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.26.0**.

## If you use the Context Hub

2.92.0 and 2.92.1 could create a second project for a client that already
had one, and send its meetings and tasks there again. It could happen with
more than 25 projects in the workspace.

After updating:

1. **Click Send past meetings once** (Settings, AI Context Hub). Each client
   goes back to its first project, and meetings that only reached the second
   one are sent to the first, with their tasks. What a project has already
   is not sent again.
2. **When that is done, check on the hub that the first project has the
   client's meetings, then delete the second one there.** The app never
   deletes anything on the hub. Notes, edits and finished tasks in the second
   project are not moved. If the client did not go back, for example because
   its first project is paused or archived, keep the second.

## Fixed

- **One project per client.** The hub lists only the 25 newest projects. An
  older one was taken for deleted. The app now asks the hub about the project
  itself, and looks a client up by name before it creates a project. When the
  hub does not answer, nothing is sent. Without a clear answer, no project is
  created.
- **Attendees.** Someone the calendar could not look up is no longer listed
  with a long directory path instead of a name.
