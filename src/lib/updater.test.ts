/**
 * What the Download button does with the shell's answer.
 *
 * The shell checks the installer against GitHub's checksum before it
 * runs it (src-tauri/src/update.rs) and says which of two things went
 * wrong. Only one of them may end in the browser.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const invoke = vi.hoisted(() => vi.fn());
const openExternal = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/core", () => ({ invoke }));
vi.mock("@/lib/api", () => ({ openExternal }));

import RELEASE from "../../src-tauri/src/fixtures/latest_release.json";
import { downloadUpdate } from "./updater";

const release = {
  url: "https://github.com/joshuarodriguez82/meeting-recorder-v2/releases/tag/v2.91.1",
  assets: RELEASE.assets.map((a) => ({
    name: a.name, url: a.browser_download_url,
  })),
};
const setup = release.assets.find((a) => a.name.endsWith(".exe"))!;

beforeEach(() => {
  invoke.mockReset();
  openExternal.mockReset();
  vi.stubGlobal("navigator", { userAgent: "Mozilla/5.0 (Windows NT 10.0)" });
});

describe("downloading an update on Windows", () => {
  it("lets the shell fetch and start the installer", async () => {
    invoke.mockResolvedValue(undefined);
    expect(await downloadUpdate(release)).toBe(setup.name);
    expect(invoke).toHaveBeenCalledWith(
      "download_and_run_update", { url: setup.url });
    expect(openExternal).not.toHaveBeenCalled();
  });

  it("uses the browser when the shell could not fetch it", async () => {
    invoke.mockRejectedValue({ kind: "unavailable", message: "timed out" });
    expect(await downloadUpdate(release)).toBe(setup.name);
    expect(openExternal).toHaveBeenCalledWith(setup.url);
  });

  it("does not send the user to a file that failed the check", async () => {
    invoke.mockRejectedValue({
      kind: "unverified",
      message: "The download does not match the checksum of the release.",
    });
    await expect(downloadUpdate(release)).rejects.toThrow("checksum");
    expect(openExternal).not.toHaveBeenCalled();
  });
});
