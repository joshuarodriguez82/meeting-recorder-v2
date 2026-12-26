# v2.92.1: meeting records on the Context Hub read well and are complete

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

## What changed

- **Plain text.** Headings and names arrived with stray symbols, such as
  `*Date:** Monday`.
- **Whole summaries.** A summary ended at its 30th line, which is the most
  the hub takes. Short lines are joined now so that all of it fits. When a
  very long one still does not, its last line says how many are missing.
- **The right time.** Local times were sent as UTC, so meetings were filed
  some hours off.
- **No second record.** Sending a meeting again after it was reprocessed
  added another record. It corrects the first one now.

Decisions, tasks and next steps are not affected by any of these.
