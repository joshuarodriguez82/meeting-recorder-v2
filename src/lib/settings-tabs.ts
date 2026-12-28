/** The tabs of Settings, in their order. */
export const SETTINGS_TABS = [
  { id: "setup", label: "Setup" },
  { id: "integrations", label: "Templates & Integrations" },
  { id: "recording", label: "Recording & Co-Pilot" },
  { id: "data", label: "Data & Diagnostics" },
  { id: "appearance", label: "Appearance" },
] as const;

export type SettingsTab = (typeof SETTINGS_TABS)[number]["id"];
export const isSettingsTab = (id: string | undefined): id is SettingsTab =>
  SETTINGS_TABS.some((t) => t.id === id);
