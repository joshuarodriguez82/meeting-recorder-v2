import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createNotifier } from "./notify";

type Notifier = ReturnType<typeof createNotifier>;
let toast: Notifier;
const shown = () => toast.current().map((n) => n.message);

beforeEach(() => {
  vi.useFakeTimers();
  toast = createNotifier();
});
afterEach(() => vi.useRealTimers());

describe("messages", () => {
  it("shows the newest first and lets each go after its time", () => {
    toast.success("Saved");
    toast.error("Couldn't sync");
    expect(shown()).toEqual(["Couldn't sync", "Saved"]);
    vi.advanceTimersByTime(5_000);
    expect(shown()).toEqual(["Couldn't sync"]);
    vi.advanceTimersByTime(5_000);
    expect(shown()).toEqual([]);
  });

  it("keeps one that must be dismissed until it is", () => {
    const id = toast.error("Only your mic is recording", { duration: Infinity });
    vi.advanceTimersByTime(3_600_000);
    expect(shown()).toHaveLength(1);
    toast.dismiss(id);
    expect(shown()).toEqual([]);
  });

  it("replaces a message with the same id, its time and its buttons too", () => {
    const id = toast.loading("Drafting…");
    toast.error("Problem", { id: "x", duration: Infinity, action: { label: "Open", onClick() {} } });
    toast.success("Drafted", { id });
    toast.success("Fixed", { id: "x" });
    expect(shown()).toEqual(["Fixed", "Drafted"]);
    expect(toast.current()[0].action).toBeUndefined();
    vi.advanceTimersByTime(5_000);
    expect(shown()).toEqual([]);
  });

  it("does not stack the same words, and starts their time again", () => {
    toast.error("Couldn't save");
    vi.advanceTimersByTime(9_000);
    toast.error("Couldn't save");
    expect(shown()).toEqual(["Couldn't save"]);
    vi.advanceTimersByTime(9_000);
    expect(shown()).toHaveLength(1);
  });

  it("holds every message while one is being read", () => {
    toast.success("Saved");
    toast.pause();
    toast.success("Also saved");
    vi.advanceTimersByTime(60_000);
    expect(shown()).toHaveLength(2);
    toast.resume();
    vi.advanceTimersByTime(5_000);
    expect(shown()).toEqual([]);
  });

  it("makes room without dropping one that waits to be dismissed", () => {
    toast.error("Only your mic is recording", { duration: Infinity });
    for (let i = 0; i < 9; i += 1) toast.info(`note ${i}`);
    expect(shown()).toHaveLength(6);
    expect(shown()).toContain("Only your mic is recording");
    expect(shown()[0]).toBe("note 8");
  });

  it("tells whoever is listening, and stops when they leave", () => {
    const heard = vi.fn();
    const stop = toast.subscribe(heard);
    toast.info("one");
    expect(heard).toHaveBeenCalledTimes(1);
    stop();
    toast.info("two");
    expect(heard).toHaveBeenCalledTimes(1);
  });
});
