# v3.0.1: Everything fits

## Install (macOS)

> v3.0.1 needs **a Mac with Apple Silicon (M1 or later)** and Python 3.12.
> The app opens on an Intel Mac, but its backend can't be installed there.
> On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_3.0.1_universal.zip`.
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
> ditto -x -k Meeting.Recorder_3.0.1_universal.zip /Applications
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> This also updates an older version. Recordings and settings are kept
> outside the app.
>
> **Windows users**: download `Meeting.Recorder_3.0.1_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

The Chrome extension stays at **1.26.0**. Recordings, settings and the Context
Hub connection carry over. There is nothing to set up again.

## Fixed

- **Tables ran off the page.** With long names, or with the scroll bar always
  shown, the last columns and the Actions menu were cut off. A table now
  measures its room. What does not fit moves to a small line under the name.
  To sort by such a column, use the table's preferences.
- **Long warnings filled the list.** Sessions says a problem in a few words,
  such as "About 6 min of audio missing". The meeting's details have the full
  explanation. Tracks that drifted a little apart are only named there.
- **Meetings that are in two folders looked lost.** An archive with copies of
  your meetings set off a warning that some files are not shown. Copies are
  now counted as copies. The warning is for files that can't be read.
- **The size under the menu counted too many meetings.** It counted the files
  beside a meeting as meetings too. It now says how much the recordings take
  and how many audio files there are. Settings shows the right count.
- Dates with a time stay on one line on a Mac.
- The folder warning no longer touches the page title.
- On a small window, the usage guide gives its text the full width.

## License

The repository now has its MIT license file.
