# v2.91.1: Save Settings now connects Context Hub

## Install (macOS)

> v2.91.1 ships **a single universal `.zip`** that runs on every Mac
> (Apple Silicon and Intel). On the [Releases page](https://github.com/joshuarodriguez82/meeting-recorder-v2/releases),
> grab `Meeting.Recorder_2.91.1_universal.zip`.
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
> unzip -o Meeting.Recorder_2.91.1_universal.zip
> mv "Meeting Recorder.app" /Applications/
> xattr -cr "/Applications/Meeting Recorder.app"
> open "/Applications/Meeting Recorder.app"
> ```
>
> **Windows users**: download `Meeting.Recorder_2.91.1_x64-setup.exe`
> or `.msi` and double-click. No Gatekeeper / quarantine handling
> needed.

## No extension update

App-only. The Chrome extension stays at **1.25.0**.

## Save Settings connects Context Hub

In 2.91.0 the AI Context Hub card in Settings saved only through its
own **Connect** button. Typing the hub address and token and clicking
**Save Settings** at the bottom of the page saved nothing for the hub,
and the card came back empty.

- **Save Settings** now connects the hub too, whenever the card has
  changes, and says whether the hub connected.
- If the hub refuses the connection, the reason stays on the card in
  red (for example "Not connected: The hub rejected the personal access
  token") instead of in a message that disappears.
- **Send past meetings** is always shown. It is greyed out until the hub
  is connected, and the card says when it is not connected yet or has
  unsaved changes.

## Set up Context Hub (unchanged from 2.91.0)

- **Settings → Templates & Integrations → AI Context Hub**: enter the hub
  address and a personal access token, leave Workspace ID blank for your
  personal workspace, then **Connect** (or **Save Settings**).
- Each client's meetings go to the hub project named after the client,
  created the first time one of its meetings is sent.
- Click **Send past meetings** once connected to send what you already
  recorded.
