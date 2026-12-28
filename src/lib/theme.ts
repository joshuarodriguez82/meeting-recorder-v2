// Appearance: light, dark, or the same as the computer.
//
// Light until chosen otherwise, so an upgrade never switches someone's
// screen behind their back.
//
// Kept on this device in localStorage: it is how this screen looks, not
// data about meetings. Applied as two classes: `awsui-dark-mode` on
// <body>, which is Cloudscape's, and `dark` on <html> for the app's own
// styles. public/theme-init.js does the same before first paint, so a
// dark screen never flashes white; theme.test.ts keeps the two in step.

export type ThemeMode = "system" | "light" | "dark";

export interface ThemePrefs {
  mode: ThemeMode;
}

export const THEME_STORAGE_KEY = "mr-theme";
export const DEFAULT_THEME: ThemePrefs = { mode: "light" };
export const DARK_CLASS = "awsui-dark-mode";

const MODES: ThemeMode[] = ["system", "light", "dark"];

/** What is stored, with anything unknown or missing as the default. Up
 *  to 2.93 it also held a colour theme, which is ignored. */
export function parseTheme(raw: string | null | undefined): ThemePrefs {
  try {
    const v = JSON.parse(raw ?? "") as Partial<ThemePrefs> | null;
    return MODES.includes(v?.mode as ThemeMode)
      ? { mode: v?.mode as ThemeMode }
      : { ...DEFAULT_THEME };
  } catch {
    return { ...DEFAULT_THEME };
  }
}

// What was chosen since the app opened, for when it cannot be stored.
let chosen: ThemePrefs | null = null;

export function loadTheme(): ThemePrefs {
  if (chosen) return chosen;
  try {
    return parseTheme(localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return { ...DEFAULT_THEME };
  }
}

/** Whether the mode comes out dark right now. */
export function isDark(mode: ThemeMode, systemDark: boolean): boolean {
  return mode === "dark" || (mode === "system" && systemDark);
}

function systemPrefersDark(): boolean {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  } catch {
    return false;
  }
}

export function applyTheme(prefs: ThemePrefs): void {
  const dark = isDark(prefs.mode, systemPrefersDark());
  document.documentElement.classList.toggle("dark", dark);
  document.body.classList.toggle(DARK_CLASS, dark);
}

const CHANGED = "mr-theme-change";

export function saveTheme(prefs: ThemePrefs): void {
  chosen = prefs;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // Storage blocked: the choice still applies until the app closes.
  }
  applyTheme(prefs);
  window.dispatchEvent(new CustomEvent(CHANGED));
}

/** For useSyncExternalStore: the choice, wherever it was made. */
export function subscribeTheme(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

/** Follow the computer when it switches while the app is open. Returns
 *  the way to stop. */
export function watchSystemTheme(get: () => ThemePrefs): () => void {
  try {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (get().mode === "system") applyTheme(get());
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  } catch {
    return () => {};
  }
}
