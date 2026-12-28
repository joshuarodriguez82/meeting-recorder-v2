/** Which system this is, for words that differ. False where the pages are
 *  built, which has no browser. */
const agent = () => (typeof navigator === "undefined" ? "" : navigator.userAgent.toLowerCase());

export const isMac = () => agent().includes("mac");

/** A file in the app's own folder, as this system writes it. */
export function inDataFolder(file: string): string {
  if (isMac()) return `~/Library/Application Support/MeetingRecorder/${file}`;
  if (agent().includes("linux")) return `~/.config/MeetingRecorder/${file}`;
  return `%LOCALAPPDATA%\\MeetingRecorder\\${file}`;
}
