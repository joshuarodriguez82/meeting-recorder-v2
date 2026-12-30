/**
 * The usage guide. Each topic is the markdown that <Prose> draws, with
 * two things more, read by `guideParts`: `code`, and links, which go to
 * the web or, as (page:settings/integrations), to a page of the app.
 */

export interface GuideTopic {
  id: string;
  title: string;
  text: string;
}

export interface GuideGroup {
  title: string;
  topics: GuideTopic[];
}

const START: GuideTopic[] = [
  {
    id: "setup",
    title: "Set up the app",
    text: `
Meeting Recorder records your meetings, writes them down and tells the voices apart on this computer. An AI service of your choice then writes the summary, action items, decisions and requirements from the text.

## What you need
1. **An AI service**, for everything written from the transcript. Choose it in [Settings](page:settings), under **Setup**. See [Choose an AI service](guide:ai).
2. **A HuggingFace token**, to tell the voices apart. It is free. Create one of the type **Read** at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
3. **Two licenses accepted** with the same HuggingFace account: [speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1) and [segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0). Without both, the first meeting you process fails with error 403.

Click **Save settings** and restart the app. The first meeting you process then takes longer, as the voice models are downloaded once.

## Worth doing next
- Choose your microphone and system audio on [Record](page:record).
- Add the names and shorthand of your trade under **Domain terminology** in [Settings](page:settings/data), so the transcript spells them right.
- Connect the [AI Context Hub](guide:hub) or [an AI assistant](guide:assistant).

## Your calendar
- **Windows:** the app reads Classic Outlook. New Outlook can't be read, so use the Chrome extension with it.
- **Mac:** the app reads the Calendar app. Allow it when macOS asks.
- **Either:** the [Chrome extension](guide:extension) reads Outlook on the web.
`,
  },
  {
    id: "ai",
    title: "Choose an AI service",
    text: `
Choose it in [Settings](page:settings), under **Setup**. Click **Save settings**, then **Test connection** to see whether it works.

| Service | Cost | Good to know |
|---|---|---|
| Anthropic (Claude) | Usually a cent or less for a meeting with Haiku | The best results, and it can see your screenshots. Needs a key from [console.anthropic.com](https://console.anthropic.com/settings/keys). |
| Groq | Free tier | Very fast. Has daily limits. |
| Google Gemini | Free tier | Has daily limits. |
| OpenRouter | Free models | About 50 requests a day over all free models. Key at [openrouter.ai](https://openrouter.ai/settings/keys). |
| Ollama | Free | Runs on this computer, so no text leaves it. See [Run the AI on this computer](guide:ollama). |
| Custom | Depends | Any service that speaks the OpenAI protocol, at its base URL. |

- **Which Claude model?** Haiku is enough for most meetings. Sonnet costs about 20 times as much and Opus about 40 times.
- **A model that is not in the list:** type its exact id.
- **After a change,** restart the app. Meetings you processed before stay as they are. Open one and run an AI action again to have it rewritten.
- **Screenshots** are only seen by Claude. Other services get the text alone.
`,
  },
  {
    id: "ollama",
    title: "Run the AI on this computer",
    text: `
Ollama runs a model on your own machine. It costs nothing and no text leaves the computer. It writes less well than Claude, and is a good match for the Live Co-Pilot, which looks at the call many times an hour.

1. Install it from [ollama.com/download](https://ollama.com/download).
2. In a terminal, run \`ollama pull llama3.1\`. It is about 5 GB. For an older computer, \`ollama pull llama3.2:3b\` is about 2 GB.
3. Open \`http://localhost:11434\` in a browser. It should say that Ollama is running.
4. **For everything:** in [Settings](page:settings), under **Setup**, choose Ollama as the AI provider and pick the model.
5. **Only for the Co-Pilot:** in [Settings](page:settings/recording), under **Recording & Co-Pilot**, turn on the Co-Pilot, then **Use a different model for the Co-Pilot** and choose Ollama there. Summaries stay with your main service.

If the Co-Pilot says its model is too slow, use a smaller model or a cloud one.
`,
  },
];

const RECORD: GuideTopic[] = [
  {
    id: "record",
    title: "Record a meeting",
    text: `
1. On [Record](page:record), click **Use** on an upcoming meeting, or type a name. Click a meeting's title to see who is invited and what for, and to join it.
2. Set the **client**, and the project if there is one. That is what brings its meetings together later. A client is filled in by itself when you have met those people before.
3. Pick a **template**. It decides what the summary keeps. See [Summary templates](guide:templates).
4. Check that it says **Ready to record**, and click **Start recording**.
5. Click **Stop** when you are done. The transcript, summary and the rest are made in the background.

## Both sides of the call
- **Microphone** is you. **System audio** is everyone else. Without it, only your own voice is recorded.
- **Windows:** choose the speakers or headset you listen on.
- **Mac, version 13 or later:** choose **System audio — all apps**, and allow Screen & System Audio Recording when macOS asks. Then stop, and start the recording again.
- **Everyone in one room:** turn on **Conference room mode**. Only the microphone is recorded, so nobody is heard twice.
- **No headset?** If the others' voices show up under your name, try **Echo cancellation** in [Settings](page:settings/recording).

Your choices are kept, also when a device was unplugged in between.

## While it runs
- **Live transcript** shows what is said, as **You** and **Them**. It can have mistakes. The full transcript is made afterwards from the recording.
- **Look something up** finds a phrase in this call, asks the AI about it, or asks your past meetings.
- **Recap** sums up the call so far, for when you joined late or lost the thread.
- **Screenshot** adds a picture of your screen to the meeting. Claude uses it for the summary.
- **Call notes** are saved with the meeting, and the AI trusts them more than the transcript.
- **Co-Pilot** suggests questions, risks and follow-ups. See [Live Co-Pilot](guide:copilot).
`,
  },
  {
    id: "auto-record",
    title: "Record from the calendar",
    text: `
Turn on **Auto-record** at the top of the upcoming meetings on [Record](page:record). The app then starts recording when a meeting begins.

- **Which meetings:** every one with a start and an end time, with or without a join link. That includes meetings in a room and time you blocked for yourself. Never one that lasts all day.
- **Leave one out:** open its actions and choose **Never auto-record**. That is for the whole series.
- **Leave out by title:** add words to skip in [Settings](page:settings/integrations).
- **Your own recording goes first.** While one runs, no other is started.

## When it stops
[Settings](page:settings/recording) has limits that catch a recording you forgot. As they come, you are warned after 5 minutes of silence and 5 minutes past the meeting's end, and every recording stops after 4 hours. You can also have it stop by itself after silence or past the end.
`,
  },
  {
    id: "copilot",
    title: "Live Co-Pilot",
    text: `
While you record, the Co-Pilot reads the live transcript and keeps one list of what is worth acting on: **questions to ask**, **risks and assumptions**, and **follow-ups**. It knows the meeting from its invite.

- **Turn it on** in [Settings](page:settings/recording), or with the **Co-Pilot** switch during a recording. It needs the live transcript.
- **For each suggestion** choose done or dismiss, or save it as a follow-up, a decision or a note. It is not raised again.
- **Its role and the kind of meeting** can be changed during the call. You can add your own in Settings.
- **Ask about this call** answers from what was said so far.
- **Afterwards** the suggestions are on the meeting's **Co-Pilot** tab. What you dismissed stays out of the summary.

It costs about 3 cents an hour with Claude Haiku. Settings works it out for your own model. With [Ollama](guide:ollama) it is free.
`,
  },
  {
    id: "import",
    title: "Add a meeting recorded elsewhere",
    text: `
On [Sessions](page:sessions), click **Import**, or drop the files anywhere on the page.

- **Video or audio** from Teams, Zoom or any other source. Only the sound of a video is kept. Slides and shared screens in it are saved as pictures.
- **Teams and Zoom transcripts** (\`.vtt\`, \`.srt\`, \`.docx\`). Add the transcript to a recording to get the real names of who spoke.

Give each a name and a client. They are then processed like any other meeting. If some are left waiting, the **Process** button at the top of Sessions does them one after another.
`,
  },
];

const AFTER: GuideTopic[] = [
  {
    id: "meeting",
    title: "Read and correct a meeting",
    text: `
Click a meeting anywhere in the app. It opens beside the page you are on.

- **Overview:** play the recording, change the name, client, project or template, and run the AI actions.
- **Catch me up** gives you a short brief: what was asked of you, what was decided, and what is still open.
- **Speakers:** name the voices. The name goes into the transcript, and the app knows that voice in new meetings. People who introduce themselves are often named already. **Known speakers** in [Settings](page:settings/data) lists them all.
- **Notes:** what the transcript doesn't have, such as what was said after the call. The AI trusts notes more than the transcript, so this is also where to correct it.
- **Screenshots:** pictures you took, and slides found in an imported video.

## AI actions
| Action | What you get |
|---|---|
| Process | The transcript, with who said what |
| Summarize | The summary, by the template |
| Action items | Who does what, and by when |
| Decisions | What was decided, why, and what else was considered |
| Requirements | What a system must do, with priority and owner |

With **Process automatically** on, all of them run when you stop recording. Run one again after you add notes, change the template or name the speakers.

**Draft follow-up emails** writes one to each person with something to do. You read and send them yourself. It uses Classic Outlook on Windows, and Mail or Outlook on a Mac.
`,
  },
  {
    id: "templates",
    title: "Summary templates",
    text: `
A template tells the AI what a summary is for. **Pick the one that fits the meeting.** A pricing call summarized as a design review keeps the architecture and loses the discount.

- **Pre-sales:** General, Requirements Gathering, Design Review, Sprint Planning, Stakeholder Update
- **Delivery:** Delivery Kickoff, Technical Working Session, UAT & Defect Triage, Go-Live Readiness, Hypercare Review, Change Request Scoping
- **Account management:** Qualification Call, Executive Briefing, Solution Demo, Pricing & Commercial, Account Review / QBR, Competitive Displacement, Sales-to-Delivery Handoff

Two that are easy to miss:
- **Qualification Call** is about whether there is a deal. **Requirements Gathering** is about what the system must do.
- **Sales-to-Delivery Handoff** shows what was promised aloud but is not in the scope.

**Picked the wrong one?** Change it on the meeting's Overview and click **Summarize**.

Change a template or add your own in [Settings](page:settings/integrations), under **Templates & Integrations**. One that came with the app can be reset. Only the summary uses templates.
`,
  },
  {
    id: "follow-through",
    title: "Follow-ups, commitments and decisions",
    text: `
| Page | It answers | What you can set |
|---|---|---|
| [Follow-Ups](page:follow-ups) | Which action items are not done yet? | Open or done |
| [Commitments](page:commitments) | Who promised what, and is it late? | Awaiting, delivered or dismissed |
| [Decisions](page:decisions) | What did we agree, and does it still hold? | Active, implemented or superseded |

- Click an item to open it beside the list, with the meeting it came from.
- **A commitment** has the words that were said, the date it is due, and whether you or the customer made it. Pick **Overdue** to see only those that are late.
- **Superseded** is for a decision that a later one replaced.
- What you set is kept when a meeting is processed again, as long as the item is still worded the same. A commitment also keeps it when the same words from the call are quoted.
- With a session archive, it is the same on your other computers.
`,
  },
];

const CLIENTS: GuideTopic[] = [
  {
    id: "clients",
    title: "Clients and projects",
    text: `
[Clients](page:clients) keeps the meetings of one customer together. A project belongs to one client.

1. Click **New client**, and choose its meetings. **Suggest meetings** has the AI look for them.
2. Click a client to see its meetings, open actions, decisions, projects and folders.
3. Under **Projects**, click **New project**, and choose the meetings of that client.

**Renaming** changes the name on every meeting. A name that exists already makes the two one, which can't be undone. **Deleting** a client keeps its meetings.

## Folders
- **Designated folder:** what was written of each processed meeting is copied here: transcript, summary, action items, decisions, requirements, Co-Pilot suggestions, slide notes and the catch-up brief. Audio is not. Whoever can open the folder can read it.
- **Knowledge folder:** statements of work, notes and other documents. Search, answers and briefs use them.

Both are set for each computer, as the same folder can be in another place there.
`,
  },
  {
    id: "engagements",
    title: "Engagements and the Excel register",
    text: `
[Engagements](page:engagements) brings together what all meetings of a client said: requirements, decisions, action items, open questions, defects and what the Co-Pilot suggested. Something said three times is listed once, with the meetings it came from.

**Export to Excel** writes the same as a workbook, into the client's designated folder, or the recordings folder if there is none.
- **Status** and **Notes** in it are yours. The next export keeps what you wrote there.
- An item that no longer comes up stays, marked as carried over.
- **Close the workbook before you export again.** If it is open, a second file with the date in its name is written instead, so nothing of yours is lost.
`,
  },
  {
    id: "knowledge",
    title: "Search and ask",
    text: `
[Knowledge Base](page:knowledge-base) looks through all your meetings and your clients' documents.

- **Keyword** finds the exact words in meetings, not in documents. Turn on **Search inside transcripts** to look at every word that was said.
- **Meaning** finds the same thing said in other words, in documents too. "Billing concerns" also finds "worried about when the invoices come".
- **Answer** has the AI read what was found and write an answer, with links to the meetings it is from. This is the only part that costs an AI request.

Pick a client or project to look only there. A meeting must be indexed before Meaning can find it. That happens by itself, and **Search index** in [Settings](page:settings/data) shows how far it is.
`,
  },
  {
    id: "prep-brief",
    title: "Prepare for a meeting",
    text: `
[Prep Brief](page:prep-brief) writes one page from your earlier meetings: where things stand, what is still open, risks, and what to raise.

1. Pick the meeting from your calendar, or type a subject.
2. Check the client and project. The page lists the meetings it will read.
3. Add what the past can't know, such as "their CFO is new".
4. Click **Write brief**.

**Write a brief** on an upcoming meeting in [Record](page:record) does the same from the invite. [Settings](page:settings/recording) can have one made before each meeting. That costs one AI request each time.
`,
  },
  {
    id: "insights",
    title: "Insights",
    text: `
[Insights](page:insights) shows where your meeting time goes, by client, project and template, which topics keep coming up, and what has been open too long. That is a commitment past its date, or anything older than 30 days. It is worked out on this computer and costs nothing.
`,
  },
];

const CONNECT: GuideTopic[] = [
  {
    id: "hub",
    title: "AI Context Hub",
    text: `
The hub is a shared memory for AI tools. Once connected, each processed meeting is sent there, so that an assistant on any computer or phone knows what was agreed.

1. In the hub, create a personal access token: **Connect AIs**, **Advanced**, **access tokens**.
2. In [Settings](page:settings/integrations), under **Templates & Integrations**, enter the hub address and the token. Leave the workspace ID empty for your personal workspace.
3. Click **Connect**. That is once for all clients.
4. Click **Send past meetings** for what you have already. It shows how far it is, and what did not arrive and why. Keep the app open until it is done.

- **Sent:** title, times, summary, decisions, open questions, open action items, and the names of who was there.
- **Never sent:** the transcript, the audio, and the email addresses of who was there. One that is written in the summary goes with it.
- **Each client has its own project** on the hub. A meeting without a client is not sent.
- **Corrections follow.** Name a speaker or process a meeting again, and its record is corrected. One that you changed or deleted on the hub is left alone.
- **It is read back,** for Prep Brief and the Co-Pilot.
- **Your own action items** are assigned to you there. Someone else's carries their name and is assigned to nobody.
- A very long summary is cut short on the hub. It stays whole here.
`,
  },
  {
    id: "assistant",
    title: "AI assistants on this computer",
    text: `
Claude Desktop, Claude Code, Cursor and VS Code can search your meetings and answer from them. They can read, and change nothing. Meeting Recorder must be running.

1. In [Settings](page:settings/integrations), under **AI assistant access**, click **Turn on**. This is once.
2. Choose your tool and set it up. Each tool is set up on its own.
3. **Quit that tool completely and open it again.** On Windows, closing its window is not enough: right-click its icon near the clock and choose Quit.
4. Ask it something. Settings then shows when an assistant last used the app.

Good questions:
- What do I still owe anyone?
- What did we agree with Acme about pricing, and when?
- What did we promise Acme that we have not delivered?
- What did Acme never answer?

It works only on this computer. For Claude in a browser or on your phone, use the [AI Context Hub](guide:hub). What an assistant reads goes to the AI service behind it.
`,
  },
  {
    id: "extension",
    title: "Chrome extension and the Today page",
    text: `
The extension reads your Outlook calendar, your focused inbox, and your Teams activity and chats from Chrome, where you are signed in already. The calendar fills the upcoming meetings. The rest is for the Today page, which your AI service writes from it. Use it when the app can't read your calendar itself.

1. In [Settings](page:settings/integrations), under **Chrome extension**, click the button that installs its files.
2. In Chrome, open \`chrome://extensions\` and turn on **Developer mode**.
3. Click **Load unpacked** and pick the folder shown in Settings.
4. Click the extension's icon, then **Settings**. Paste the backend URL and the token from the same card, and save.

After an update of the app, install the files again and click **Reload** on the extension.

- **Capture & Send** sends your day at once. It opens a few tabs in the background and closes them again.
- **Capture automatically** in the extension's settings does it at set times, as long as Chrome is running.
- **The calendar alone** is read every 4 hours, also with that off. A tab opens in the background for it. Set **Background calendar refresh** to 0 to stop it.

## Today
Turn on **Today page** in [Settings](page:settings/recording). The app then opens on your day: top priority, agenda, who waits for an answer, and what to know. What you tick off stays ticked.

Without the extension, run a prompt in Microsoft 365 Copilot and paste what it writes with **Import briefing** on the Today page. The prompt is below.
`,
  },
];

const KEEP: GuideTopic[] = [
  {
    id: "privacy",
    title: "Where your data goes",
    text: `
- **Audio** stays on this computer. No online service gets it.
- **The text of a meeting** goes to the AI service you chose. With Claude, so do its screenshots and the slides from an imported video. With Ollama, nothing leaves the computer.
- **What the Chrome extension reads** in your calendar, inbox and Teams goes to the same AI service, for the Today page.
- **The hub, the session archive, the cloud mirror and a client's folder** get what this guide says of each, and only if you set them up.
- **Voices** you named are kept on this computer.
- **Keys and settings** are in one file that only your account can read, with a copy of the keys in Windows Credential Manager or the macOS Keychain. The file is plain text, so don't share it:
  - Windows: \`%LOCALAPPDATA%\\MeetingRecorder\\config.env\`
  - Mac: \`~/Library/Application Support/MeetingRecorder/config.env\`
`,
  },
  {
    id: "sync",
    title: "Use it on two computers",
    text: `
A **session archive** keeps your meetings the same on all your computers. It is a folder that iCloud Drive, OneDrive, Google Drive or Dropbox syncs already.

1. Make an empty folder in your cloud drive. On the second computer, wait until it is there.
2. On each computer, choose it as **Session archive** in [Settings](page:settings), under **Setup**, and save.

These go there: transcripts, notes, summaries and what you marked as done, and also clients, templates and the names you joined. These stay on each computer: audio, screenshots, the voices you named, each client's folders, and your other settings.

- **Keep the recordings folder on this computer's own disk.** A synced folder can hold up a recording and freeze it.
- **The later change wins** when you change the same meeting in two places. Syncing takes some minutes.
- **Only want the text in a shared folder?** Use the **cloud mirror**. It is never read back.
`,
  },
  {
    id: "storage",
    title: "Free up space",
    text: `
An hour of audio takes about 230 MB. [Settings](page:settings/data), under **Data & Diagnostics**, can delete old audio by itself: as it comes, 7 days after a meeting is processed, and 30 days for one that never was. It is off until you turn it on.

Only the audio goes. Transcripts, summaries, action items and decisions stay. A meeting without a transcript has nothing else left, so process it first.
`,
  },
  {
    id: "transcription",
    title: "Better or faster transcripts",
    text: `
Choose the **Whisper model** in [Settings](page:settings), under **Setup**. It is downloaded once, the first time it is used.

| Model | Download | Good for |
|---|---|---|
| Tiny | About 75 MB | A quick look. It misses words and names. |
| Base | About 150 MB | The default. Clear speech. |
| Small | About 500 MB | Most meetings, if Base makes mistakes |
| Medium | About 1.5 GB | Noisy rooms, phone lines, accents |
| Turbo | About 1.6 GB | Nearly as accurate as the largest, and much faster |
| Large v3 | About 3 GB | The most accurate, and the slowest |

- **Names and shorthand come out wrong?** Add them under **Domain terminology** in [Settings](page:settings/data). That often helps more than a larger model.
- **Set the spoken language** if you know it. A wrong one gives fluent nonsense.
- **An NVIDIA graphics card** makes it about 10 times faster. See **Transcription speed** in [Settings](page:settings/recording).
`,
  },
  {
    id: "trouble",
    title: "When something goes wrong",
    text: `
**Diagnostics** in [Settings](page:settings/data) checks the AI service, the microphone, system audio and the recordings folder. **Export diagnostics** makes one file for a bug report, without your keys.

## Only my voice was recorded
Choose your speakers or headset as **System audio** on [Record](page:record). On a Mac, choose **System audio — all apps**, and allow Meeting Recorder in System Settings, under Privacy & Security, Screen & System Audio Recording. Then start the recording again.

## The recording was cut off
If the app or the computer stopped during a recording, open the app again. It finds the audio and adds it to Sessions as a recovered meeting.

## No meetings from the calendar
- The list shows the next 7 days, so it can be right that it is empty.
- **Windows:** the app needs Classic Outlook. With New Outlook, use the [Chrome extension](guide:extension).
- **Mac:** allow Meeting Recorder in System Settings, under Privacy & Security, Calendars. It needs full access. If it is on and the list stays empty, turn it off and on again and restart the app.

## The microphone does not open
Another program may be using it, such as Teams or the camera app. Close it, or choose another microphone.

## The voices drift apart in a long recording (Windows)
The microphone and the speakers use different formats. In the Windows sound settings, set both to the same one, such as 16 bit, 48000 Hz.

## The AI does not answer
- **401:** the key is wrong or missing.
- **404:** the service does not have that model.
- **429:** you reached a limit. Free models have one for each day.
- **Ollama:** check that it is running.

## The first meeting fails with 403
Accept both HuggingFace licenses with the account of your token. See [Set up the app](guide:setup).

## The Chrome extension captures little or nothing
Open Outlook and Teams in Chrome, sign in, and capture again. If it can't reach the app, compare its backend URL with the one in [Settings](page:settings/integrations).
`,
  },
];

export const GUIDE: GuideGroup[] = [
  { title: "Start", topics: START },
  { title: "Record", topics: RECORD },
  { title: "After a meeting", topics: AFTER },
  { title: "Clients and knowledge", topics: CLIENTS },
  { title: "Connect", topics: CONNECT },
  { title: "Your data and help", topics: KEEP },
];

export const GUIDE_TOPICS = GUIDE.flatMap((g) => g.topics);

/** The groups with only the topics that have all of the words. */
export function findTopics(words: string): GuideGroup[] {
  const each = words.toLowerCase().split(/\s+/).filter(Boolean);
  return GUIDE
    .map((g) => ({
      ...g,
      topics: g.topics.filter((t) => {
        const all = `${t.title} ${t.text}`.toLowerCase();
        return each.every((w) => all.includes(w));
      }),
    }))
    .filter((g) => g.topics.length);
}

export type GuidePart =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "web"; text: string; to: string }
  | { kind: "guide"; text: string; to: string }
  | { kind: "page"; text: string; to: string; tab?: string };

/** The links and `code` in a line. */
export function guideParts(line: string): GuidePart[] {
  return line.split(/(\[[^\]]+\]\([^)]+\)|`[^`]+`)/).filter(Boolean).map((part): GuidePart => {
    const link = part.match(/^\[([^\]]+)\]\((?:(page|guide):)?([^)]+)\)$/);
    if (link) {
      const [, text, kind, to] = link;
      if (kind === "guide") return { kind, text, to };
      if (kind === "page") {
        const [page, tab] = to.split("/");
        return { kind, text, to: page, ...(tab ? { tab } : {}) };
      }
      return { kind: "web", text, to };
    }
    return /^`.+`$/.test(part)
      ? { kind: "code", text: part.slice(1, -1) } : { kind: "text", text: part };
  });
}
