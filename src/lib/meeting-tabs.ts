/** The tabs of a meeting's details, in their order. */

export const MEETING_TABS = [
  "overview", "summary", "transcript", "speakers", "actions",
  "decisions", "requirements", "notes", "screenshots", "copilot",
] as const;

export type MeetingTab = (typeof MEETING_TABS)[number];

/** Opens a meeting's details. The type is what keeps a caller from
 *  naming a tab that does not exist, which shows an empty panel. */
export type OpenMeeting = (id: string, tab?: MeetingTab) => void;
