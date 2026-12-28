/**
 * A notification from the operating system, for when the app is behind
 * other windows. Nothing outside the desktop app, where the in-app
 * message is all there is.
 */
export async function nativeNotify(title: string, body: string): Promise<void> {
  try {
    const { sendNotification, isPermissionGranted, requestPermission } =
      await import("@tauri-apps/plugin-notification");
    let granted = await isPermissionGranted();
    if (!granted) granted = (await requestPermission()) === "granted";
    if (granted) sendNotification({ title, body });
  } catch {
    // Not the desktop app.
  }
}
