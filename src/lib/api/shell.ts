/**
 * Open an http(s) URL in the user's real browser. A plain
 * <a target="_blank"> does nothing in the Tauri webview, so the
 * "Join meeting" link (and any external link) needs this. Falls back
 * to window.open outside Tauri (plain `npm run dev`).
 */
/**
 * Tell the Tauri shell whether a recording is in progress.
 *
 * The shell's backend watchdog kills an unresponsive backend so it can
 * be replaced — correct when idle, catastrophic mid-recording, because
 * the meeting can't be re-run. The Rust side can't ask the backend
 * (it's unreachable precisely when the watchdog is deciding), so the
 * UI pushes the state down. Best-effort: outside Tauri this is a no-op.
 */
export async function setRecordingActive(active: boolean): Promise<void> {
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("set_recording_active", { active });
  } catch {
    /* not running under Tauri, or the command isn't available */
  }
}

export async function openExternal(url: string): Promise<void> {
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_external", { url });
  } catch {
    window.open(url, "_blank", "noopener,noreferrer");
  }
}

/**
 * Open an OS Settings / Control Panel applet by short tag. Only known
 * panels listed in the Rust allowlist (currently just "sound") are
 * honoured — there's no path-passing API surface so the WebView can't
 * shellexec anything. Used by the Record-view audio-sync-risk banner
 * to deep-link the user into Sound Control Panel (Windows) / Sound
 * preferences (macOS) to fix a default-format mismatch.
 */
export async function openSystemSettings(panel: "sound"): Promise<void> {
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("open_system_settings", { panel });
}
