/** The steps of the first-launch tour, and whether it was seen. */

export interface TourStep {
  title: string;
  /** Written like a topic of the guide. */
  text: string;
  /** Where this step is done. */
  go?: { label: string; page: string; tab?: string };
}

export const TOUR: TourStep[] = [
  {
    title: "Welcome to Meeting Recorder",
    text: `
It records your meetings, writes them down and tells the voices apart, all on this computer. An AI service you choose then writes the summary, action items, decisions and requirements.

- **Your audio goes to no online service.**
- **The text** goes to the AI service you choose. With Claude, your screenshots do too. With a local one such as Ollama, all of it stays here.

The next steps show what to set up. You can leave now and come back to this from the Usage Guide.
`,
  },
  {
    title: "Choose an AI service",
    text: `
It writes everything made from the transcript. In Settings, choose one of these and paste its key:

- **Anthropic (Claude):** the best results, usually a cent or less for a meeting. Get a key at [console.anthropic.com](https://console.anthropic.com/settings/keys).
- **Groq, Gemini or OpenRouter:** free, with daily limits.
- **Ollama:** free, runs on this computer, and needs no key.

Save, then click **Test connection** to see that it works.
`,
    go: { label: "Open Settings", page: "settings", tab: "setup" },
  },
  {
    title: "Tell the voices apart",
    text: `
This needs a HuggingFace token. It is free.

1. Create one of the type **Read** at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
2. With the same account, accept the licenses of [speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1) and [segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0).
3. Paste the token in Settings, save, and restart the app.
`,
    go: { label: "Open Settings", page: "settings", tab: "setup" },
  },
  {
    title: "Record both sides of the call",
    text: `
On the Record page, choose two devices:

- **Microphone** is you.
- **System audio** is everyone else. Without it, only your voice is recorded.

Is everyone in one room? Turn on **Conference room mode** instead.

Then pick a meeting from your calendar or type a name, and click **Start recording**. When you click **Stop**, the transcript and summary are made by themselves. You find them under Sessions.
`,
    go: { label: "Open Record", page: "record" },
  },
  {
    title: "Say what kind of meeting it is",
    text: `
- **Template:** decides what the summary keeps. A pricing call summarized as a design review loses the discount. There are eighteen, for pre-sales, delivery and account management, and you can add your own.
- **Client:** brings all meetings of a customer together, with their open actions, decisions and requirements.

Both can be changed after the meeting. To have the summary written by another template, click **Summarize** again.
`,
    go: { label: "See the templates", page: "settings", tab: "integrations" },
  },
  {
    title: "Ask your AI about your meetings",
    text: `
- **AI Context Hub:** sends each processed meeting to your hub, so an assistant on any computer or phone knows what was agreed. Never the transcript or the audio.
- **AI assistant access:** lets Claude, Cursor or VS Code on this computer search your meetings. They can only read.

Then ask things like "What do I still owe anyone?"
`,
    go: { label: "Set it up", page: "settings", tab: "integrations" },
  },
  {
    title: "More when you want it",
    text: `
These are off until you turn them on in Settings:

- **Live Co-Pilot:** questions, risks and follow-ups during the call
- **A brief before each meeting,** from your earlier ones
- **Today page:** your day, from your calendar, inbox and Teams
- **Session archive:** the same meetings on all your computers

The Usage Guide explains each of them.
`,
    go: { label: "Open the guide", page: "help" },
  },
];

const SEEN = "mr_onboarding_dismissed_v1";

export function tourSeen(): boolean {
  try {
    return localStorage.getItem(SEEN) === "1";
  } catch {
    return false;
  }
}

export function markTourSeen() {
  try {
    localStorage.setItem(SEEN, "1");
  } catch {
    // It shows once more, no harm.
  }
}
