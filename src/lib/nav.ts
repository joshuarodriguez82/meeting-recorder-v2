/** The app's views: what the menu calls them, and what each is for. */

import type { IconProps } from "@cloudscape-design/components/icon";

export interface NavView {
  id: string;
  label: string;
  /** Under the page title. */
  description: string;
  icon: IconProps.Name;
}

const view = (
  id: string, label: string, icon: IconProps.Name, description: string,
): NavView => ({ id, label, icon, description });

/** Opt-in (Settings, Daily Briefing), so not in NAV_GROUPS. */
export const TODAY: NavView = view("today", "Today", "calendar",
  "Your day: top priority, agenda, action items and what to know");

export interface NavGroup {
  /** Null for the items that stand on their own. */
  title: string | null;
  views: NavView[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    title: null,
    views: [
      view("record", "Record", "microphone",
        "Start a new recording or pick one from your calendar"),
      view("sessions", "Sessions", "folder",
        "Every meeting you've recorded"),
      view("prep-brief", "Prep Brief", "gen-ai",
        "A brief for your next meeting, from past ones"),
    ],
  },
  {
    title: "Follow through",
    views: [
      view("follow-ups", "Follow-Ups", "check",
        "Action items from every meeting"),
      view("commitments", "Commitments", "contact",
        "Every promise made in your meetings: who owes what, and by when"),
      view("decisions", "Decisions", "flag",
        "Every decision made in your meetings"),
    ],
  },
  {
    title: "Clients and knowledge",
    views: [
      view("clients", "Clients", "group",
        "Clients and their projects, with their meetings"),
      view("engagements", "Engagements", "grid-view",
        "Each client's requirements, decisions, actions and open questions, with an Excel export"),
      view("insights", "Insights", "suggestions",
        "Where your meeting time goes, recurring topics and open loops"),
      view("knowledge-base", "Knowledge Base", "search",
        "Search every transcript and document, or ask a question and get an answer with its sources"),
    ],
  },
];

export const NAV_SUPPORT: NavView[] = [
  view("settings", "Settings", "settings",
    "API keys, devices and how the app works"),
  view("help", "Usage Guide", "status-info",
    "How to use Meeting Recorder"),
];

const ALL = [TODAY, ...NAV_GROUPS.flatMap((g) => g.views), ...NAV_SUPPORT];

// Retired ids and what replaced them. "search" and "qa" were two views
// over one index. A link or a stored value from an older version may
// still ask for them.
const RETIRED: Record<string, string> = {
  search: "knowledge-base",
  qa: "knowledge-base",
};

/** The id to show for a requested one: retired ids are rewritten. */
export function resolveNav(id: string): string {
  return RETIRED[id] ?? id;
}

export function navView(id: string): NavView | undefined {
  return ALL.find((v) => v.id === resolveNav(id));
}
