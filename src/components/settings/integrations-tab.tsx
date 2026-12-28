"use client";

import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import { AiAccess } from "./ai-access";
import { ChromeExtension } from "./chrome-extension";
import { NumberField, SelectField, TextField, type SettingsProps } from "./fields";
import { PromptLibrary, type PromptCalls } from "./prompt-library";
import { SkipPatterns } from "./skip-patterns";

const TEMPLATES: PromptCalls = {
  load: api.getTemplates,
  save: api.upsertTemplate,
  remove: api.deleteTemplate,
  reset: api.resetTemplate,
};

const CALENDARS = [
  { value: "auto", label: "Automatic" },
  { value: "extension", label: "Chrome extension only" },
  { value: "outlook", label: "Local calendar only" },
  { value: "off", label: "Off" },
];

const ABOUT_CALENDAR: Record<string, string> = {
  auto: "Your computer's calendar, and what the Chrome extension finds. If Outlook keeps asking you to sign in, pick Chrome extension only.",
  extension: "Never contacts Outlook, which ends its sign-in prompts. Record shows what the Chrome extension found in Outlook on the web. Follow-up emails come as links that open in your browser, one for each person.",
  outlook: "Outlook on Windows, or the Calendar app on a Mac. What the Chrome extension sends is not used.",
  off: "No calendar at all. Record lists no upcoming meetings, and none is recorded automatically.",
};

/** What the app works with. The hub's card is not here: it stays while
 *  another tab is open. */
export function IntegrationsTab({ settings, update }: SettingsProps) {
  const calendar = settings.calendar_source || "auto";
  return (
    <SpaceBetween size="l">
      <PromptLibrary
        id="templates"
        title="Summary templates"
        description="What the AI is asked for when it summarizes a meeting. Change them to suit yours, or add your own."
        noun={["template", "templates"]}
        calls={TEMPLATES}
        nameExample="e.g. AWS Connect Discovery"
        promptHelp="Your notes and the transcript are added after this, so there is no need to mention them."
      />
      <AiAccess />
      <Container header={<Header variant="h2">Calendar</Header>}>
        <SpaceBetween size="l">
          <SelectField
            label="Calendar source"
            description={ABOUT_CALENDAR[calendar] ?? ABOUT_CALENDAR.auto}
            value={calendar}
            onChange={(calendar_source) => update({ calendar_source })}
            options={CALENDARS}
          />
          <NumberField
            label="Notify before a meeting (minutes)"
            constraint="From 0 to 30. 0 is off."
            min={0}
            max={30}
            value={settings.notify_minutes_before}
            onChange={(notify_minutes_before) => update({ notify_minutes_before })}
          />
          <TextField
            label="Your email address (optional)"
            constraint="Nothing is sent to it. It tells What I missed who in a meeting works with you."
            value={settings.email_to}
            onChange={(email_to) => update({ email_to })}
            placeholder="user@example.com"
          />
        </SpaceBetween>
      </Container>
      <SkipPatterns />
      <ChromeExtension />
    </SpaceBetween>
  );
}
