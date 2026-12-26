/**
 * Everything that shows whether a recording runs renders again when the
 * shared status changes, and only then. An idle app that got a new object
 * each second restarted the calendar's timers each second, so no "meeting
 * starting soon" ever came.
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const recordingStatus = vi.hoisted(() => vi.fn());
vi.mock("./api", () => ({
  api: { recordingStatus }, setRecordingActive: vi.fn(),
}));
const seen = vi.hoisted(() => ({
  subscribe: null as null | ((cb: () => void) => () => void),
}));
vi.mock("react", () => ({
  useSyncExternalStore: (subscribe: typeof seen.subscribe, get: () => unknown) => {
    seen.subscribe = subscribe;
    return get();
  },
}));

import { useRecordingStatus } from "./recording-status";

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

it("tells its readers of a change, not of every poll", async () => {
  recordingStatus.mockImplementation(async () => ({ is_recording: false }));
  useRecordingStatus();
  const changed = vi.fn();
  const stop = seen.subscribe!(changed);
  await vi.advanceTimersByTimeAsync(5_000);
  expect(recordingStatus.mock.calls.length).toBeGreaterThan(3);
  expect(changed).toHaveBeenCalledTimes(1);

  const idle = useRecordingStatus();
  await vi.advanceTimersByTimeAsync(2_000);
  expect(useRecordingStatus()).toBe(idle);

  recordingStatus.mockImplementation(async () => ({ is_recording: true }));
  await vi.advanceTimersByTimeAsync(1_000);
  expect(changed).toHaveBeenCalledTimes(2);
  expect(useRecordingStatus().status?.is_recording).toBe(true);
  stop();
});
