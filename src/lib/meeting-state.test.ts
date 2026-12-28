import { describe, expect, it } from "vitest";
import {
  dateRank, finalizeNote, isWaiting, justImported, meetingProblems, meetingProgress,
  problemLabels,
} from "./meeting-state";

const NOW = Date.parse("2026-12-28T12:00:00Z");
const started = "2026-12-28T11:58:00Z";

describe("saving a recording", () => {
  it("names echo cancellation only when it is running", () => {
    const s = { finalize_status: "finalizing" as const, finalize_started_at: started };
    expect(finalizeNote({ ...s, finalize_aec_requested: true }, NOW)?.text)
      .toMatch(/2m 0s so far.*Echo cancellation can take several minutes/);
    for (const requested of [false, undefined]) {
      const text = finalizeNote({ ...s, finalize_aec_requested: requested }, NOW)?.text;
      expect(text).not.toMatch(/echo/i);
      expect(text).toMatch(/few seconds/);
    }
  });

  it("tells waiting, failed and done apart", () => {
    expect(finalizeNote({ finalize_status: "queued" }, NOW)?.text).toMatch(/^Waiting for another/);
    expect(finalizeNote({ finalize_status: "failed", finalize_error: "disk full" }, NOW))
      .toEqual({ type: "error", text: "The audio could not be saved: disk full" });
    expect(finalizeNote({ finalize_status: null }, NOW)).toBeNull();
    expect(finalizeNote({ finalize_status: "finalizing", finalize_started_at: "?" }, NOW)?.text)
      .not.toMatch(/NaN|so far/);
  });
});

describe("what went wrong", () => {
  it("puts a missing side of the conversation first", () => {
    const notes = meetingProblems({
      sync_warning: "Drift", audio_integrity_warning: "Short",
      processing_error: "Timed out.", capture_warning: "Only your mic",
    });
    expect(notes.map((n) => n.type)).toEqual(["error", "error", "warning", "info"]);
    expect(notes[0].text).toBe("Only your mic");
    expect(meetingProblems({})).toEqual([]);
  });

  it("is a few words in a list, and not a small drift", () => {
    const say = (s: Parameters<typeof problemLabels>[0]) => problemLabels(s).map((n) => n.text);
    expect(say({
      audio_integrity_warning: "The saved audio (14 min) is shorter than the 20-min capture window.",
      audio_expected_duration_s: 1200, audio_actual_duration_s: 842,
      sync_warning: "Sync integrity: mic and system-audio tracks drifted ~357s apart.",
    })).toEqual(["About 6 min of audio missing"]);
    expect(say({ audio_integrity_warning: "Short" })).toEqual(["Some audio missing"]);
    expect(say({ capture_warning: "Other participants were not recorded \u2014 system audio never started." }))
      .toEqual(["Other people not recorded"]);
    expect(say({ capture_warning: "Other participants were not recorded for part of this meeting \u2014 it dropped out." }))
      .toEqual(["Other people partly missing"]);
    expect(say({ finalize_status: "failed", processing_error: "429" })).toEqual(["Audio not saved", "Processing failed"]);
    expect(say({ sync_warning: "Sync integrity: mic and system-audio tracks drifted ~2s apart." })).toEqual([]);
  });

  it("still names sound that is really missing, though the check calls it sync", () => {
    const say = (sync_warning: string, more = {}) =>
      problemLabels({ sync_warning, ...more }).map((n) => n.text);
    const behind = "Sync integrity: mic captured 55 min of a 60-min window (~288s behind real time).";
    expect(say(behind)).toEqual(["About 5 min of your microphone missing"]);
    expect(say(behind.replace("288", "45"))).toEqual(["About 45 seconds of your microphone missing"]);
    expect(say(behind.replace("288", "4"))).toEqual([]);
    // Said once already.
    expect(say(behind, { audio_integrity_warning: "Short" })).toEqual(["Some audio missing"]);
    expect(say("Sync integrity: 3 block(s) of system audio could not be written in time and are silence."))
      .toEqual(["Some system audio missing"]);
  });
});

describe("the order by date", () => {
  const recorded = { started_at: "2026-12-28T10:00:00Z", imported_at: null };
  const imported = { started_at: "2026-12-01T10:00:00Z", imported_at: "2026-12-28T09:00:00Z" };
  const later = { started_at: "2026-11-01T10:00:00Z", imported_at: "2026-12-28T11:00:00Z" };

  it("keeps a fresh import on top for a day, the latest first", () => {
    const by = (now: number) => [recorded, imported, later]
      .sort((a, b) => dateRank(b, now) - dateRank(a, now));
    expect(by(NOW)).toEqual([later, imported, recorded]);
    expect(by(NOW + 48 * 3600 * 1000)).toEqual([recorded, imported, later]);
    expect(justImported(recorded, NOW)).toBe(false);
    expect(dateRank({ started_at: "", imported_at: null }, NOW)).toBe(0);
  });
});

it("counts a meeting as waiting only when it has audio and nobody is on it", () => {
  const s = { audio_exists: true, has_transcript: false, processing_now: false };
  expect(isWaiting(s)).toBe(true);
  expect(isWaiting({ ...s, audio_exists: false })).toBe(false);
  expect(isWaiting({ ...s, has_transcript: true })).toBe(false);
  expect(isWaiting({ ...s, processing_now: true })).toBe(false);
});

describe("how far a meeting got", () => {
  const all = {
    audio_exists: true, processing_now: false, has_transcript: true, has_summary: true,
    has_action_items: true, has_decisions: true, has_requirements: true,
  };
  const none = {
    ...all, has_transcript: false, has_summary: false, has_action_items: false,
    has_decisions: false, has_requirements: false,
  };

  it("names what is missing when it stopped halfway", () => {
    expect(meetingProgress(all).text).toBe("Ready");
    expect(meetingProgress({ ...all, has_summary: false, has_decisions: false }))
      .toEqual({ type: "pending", text: "No summary, decisions" });
    expect(meetingProgress(none).text).toBe("Not processed");
  });

  it("tells a missing audio file from one that was never processed", () => {
    expect(meetingProgress({ ...all, audio_exists: false }).text).toBe("Ready, no audio file");
    expect(meetingProgress({ ...none, audio_exists: false }).text).toBe("No audio or transcript");
  });

  it("says what is going on before what is missing", () => {
    expect(meetingProgress({ ...none, processing_now: true }).text).toBe("Processing");
    expect(meetingProgress({ ...none, finalize_status: "queued" }).text).toBe("Waiting to be saved");
    expect(meetingProgress({ ...none, finalize_status: "failed" }).type).toBe("error");
  });
});
