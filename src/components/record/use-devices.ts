"use client";

import { useEffect, useRef, useState } from "react";
import { api, type AudioDevice, type AudioSyncRisk, type MicProbe } from "@/lib/api";
import { reselectByName } from "@/lib/audio-devices";

// Chosen by name: the numbers change when a device is plugged in.
const MIC_KEY = "mr.micDeviceName";
const OUT_KEY = "mr.outputDeviceName";
const ROOM_KEY = "conferenceRoomMode";

const stored = (key: string): string | null => {
  try { return localStorage.getItem(key); } catch { return null; }
};
const store = (key: string, value: string) => {
  try { localStorage.setItem(key, value); } catch { /* storage unavailable */ }
};
const savedSpeaker = () => {
  const name = stored(OUT_KEY);
  return name === "__none__" ? null : name;
};

/** What the microphone did when it was opened to see whether it can be. */
export type MicCheck = MicProbe | "checking" | null;

/** The sound devices, which are chosen, and whether they will do. */
export function useDevices(recording: boolean) {
  const [mics, setMics] = useState<AudioDevice[]>([]);
  const [speakers, setSpeakers] = useState<AudioDevice[]>([]);
  const [micIndex, setMicIndex] = useState<number | null>(null);
  const [speakerIndex, setSpeakerIndex] = useState<number | null>(null);
  // A room with everyone in it: one microphone, and no other side.
  const [roomMode, setRoom] = useState(() => stored(ROOM_KEY) === "1");

  useEffect(() => {
    let live = true;
    api.getAudioDevices().then((found) => {
      if (!live) return;
      setMics(found.input);
      setSpeakers(found.output);
      setMicIndex(reselectByName([], null, found.input, stored(MIC_KEY)));
      setSpeakerIndex(reselectByName([], null, found.output, savedSpeaker()));
    }).catch((e) => console.error("The sound devices could not be read", e));
    return () => { live = false; };
  }, []);

  // Look again when the window comes back: a headset is connected in the
  // system's own menu, away from here. The backend never scans during a
  // recording. A scan renumbers the devices, so the choice goes by name.
  const current = useRef({ mics, speakers, micIndex, speakerIndex });
  useEffect(() => { current.current = { mics, speakers, micIndex, speakerIndex }; });
  useEffect(() => {
    if (recording) return;
    let live = true;
    let last = 0;
    const look = async () => {
      if (Date.now() - last < 10_000) return;
      last = Date.now();
      const found = await api.getAudioDevices(true).catch(() => null);
      if (!live || !found?.refreshed) return;
      const now = current.current;
      setMics(found.input);
      setSpeakers(found.output);
      setMicIndex(reselectByName(now.mics, now.micIndex, found.input, stored(MIC_KEY)));
      setSpeakerIndex(
        reselectByName(now.speakers, now.speakerIndex, found.output, savedSpeaker()));
    };
    window.addEventListener("focus", look);
    return () => { live = false; window.removeEventListener("focus", look); };
  }, [recording]);

  const mic = mics.find((d) => d.index === micIndex) ?? null;
  const speaker = speakers.find((d) => d.index === speakerIndex) ?? null;
  const micName = mic?.name;
  const speakerName = speaker?.name;
  useEffect(() => { if (micName) store(MIC_KEY, micName); }, [micName]);
  useEffect(() => { if (speakerName) store(OUT_KEY, speakerName); }, [speakerName]);

  // A device that is chosen can still refuse to open, and Start is too
  // late to find out (field report 2026-09-09). Never while recording:
  // two threads in the sound library at once have crashed it.
  const [answer, setAnswer] = useState<{ index: number; probe: MicProbe | null } | null>(null);
  useEffect(() => {
    if (recording || micIndex === null) return;
    let live = true;
    api.probeMic(micIndex)
      .then((probe) => { if (live) setAnswer({ index: micIndex, probe }); })
      // Could not be tried: neither working nor broken.
      .catch(() => { if (live) setAnswer({ index: micIndex, probe: null }); });
    return () => { live = false; setAnswer(null); };
  }, [micIndex, recording]);
  const micCheck: MicCheck = answer?.index === micIndex ? answer.probe
    : micIndex === null || recording ? null : "checking";

  // Windows resamples each side on its own. Two different formats drift
  // apart over a long meeting, 31 s in 49 minutes in one field report.
  const [risk, setRisk] = useState<{ pair: string; risk: AudioSyncRisk } | null>(null);
  const pair = micName && speakerName && !recording && !roomMode
    ? `${micName}\n${speakerName}` : null;
  useEffect(() => {
    if (!pair) return;
    let live = true;
    const [a, b] = pair.split("\n");
    api.getAudioSyncRisk(a, b)
      .then((r) => { if (live) setRisk({ pair, risk: r }); })
      .catch(() => {});
    return () => { live = false; };
  }, [pair]);

  return {
    mics, speakers, mic, speaker, micCheck, roomMode,
    chooseMic: setMicIndex,
    chooseSpeaker: setSpeakerIndex,
    setRoomMode: (on: boolean) => { setRoom(on); store(ROOM_KEY, on ? "1" : "0"); },
    syncRisk: risk && risk.pair === pair && risk.risk.level === "warn" ? risk.risk : null,
  };
}

export type Devices = ReturnType<typeof useDevices>;
