"use client";

import { useEffect, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import { toast } from "@/lib/notify";
import { Status } from "@/components/common/status";

type Gpu = Awaited<ReturnType<typeof api.getGpuStatus>>;

interface Runtime {
  id: "cpu" | "cuda" | "mps" | "directml";
  about: string;
  size: string;
  /** On by itself: there is nothing to install or switch. */
  automatic?: boolean;
  /** Why it can't be had. */
  not?: string;
}

const NAMES: Record<string, string> = {
  cpu: "Processor (CPU)", cuda: "NVIDIA (CUDA)", mps: "Apple Silicon (Metal)",
  directml: "AMD (DirectML)", rocm: "AMD (ROCm)", unknown: "Not known",
};
const nameOf = (id: string) => NAMES[id] ?? id;

const WINDOWS: Runtime[] = [
  {
    id: "cpu", size: "Comes with the app",
    about: "Works on any computer. An hour of meeting takes about 3 to 6 minutes.",
  },
  {
    id: "cuda", size: "About 2.2 GB to download",
    about: "About 10 times faster. Needs an NVIDIA card that supports CUDA 12.",
  },
  {
    // The app's Python is 3.13 and torch-directml is made for 3.10 only.
    id: "directml", size: "",
    about: "For AMD Radeon cards.",
    not: "Microsoft has not made it for the version of Python this app uses.",
  },
];

// Apple's computers have no NVIDIA cards, and DirectML is Windows only.
const MACOS: Runtime[] = [
  {
    id: "mps", size: "Comes with the app", automatic: true,
    about: "Uses the graphics part of an M1 or later. There is nothing to install or switch.",
  },
  {
    id: "cpu", size: "Installs the version without graphics",
    about: "Slower. Use it only if a model gives trouble with Metal.",
  },
];

/** What turns speech into text on this computer, and the faster ways. */
export function Graphics() {
  const [gpu, setGpu] = useState<Gpu | null>(null);
  const [failed, setFailed] = useState("");
  const [asked, setAsked] = useState<Runtime["id"] | null>(null);
  const [starting, setStarting] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const gone = useRef(false);

  const running = starting || !!gpu?.task.running;
  const [look] = useState(() => async () => {
    try {
      const now = await api.getGpuStatus();
      if (gone.current) return;
      setGpu(now);
      setFailed("");
    } catch (e) {
      if (!gone.current) setFailed(e instanceof Error ? e.message : String(e));
    }
  });
  useEffect(() => {
    gone.current = false;
    void look();
    return () => { gone.current = true; };
  }, [look]);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => void look(), 2000);
    return () => clearInterval(timer);
  }, [running, look]);

  // The program that is running still has the old one loaded.
  const waiting = !running && gpu?.task.phase === "complete" && asked && asked !== gpu.current ? asked : null;

  const install = async (id: Runtime["id"]) => {
    if (id === "mps") return;
    setAsked(id);
    setStarting(true);
    try {
      await api.installGpuBackend(id);
      await look();
    } catch (e) {
      setAsked(null);
      toast.error(`${nameOf(id)} was not installed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setStarting(false);
    }
  };

  const restart = async () => {
    setRestarting(true);
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("restart_backend");
      for (let i = 0; i < 30; i += 1) {
        await new Promise((r) => setTimeout(r, 1000));
        if (await api.health().then(() => true, () => false)) break;
      }
      setAsked(null);
      await look();
      toast.success("The backend has restarted with the new one.");
    } catch (e) {
      toast.error(`It did not restart: ${e instanceof Error ? e.message : e}`);
    } finally {
      setRestarting(false);
    }
  };

  const { detected, current, task } = gpu ?? {};
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description={current ? `In use now: ${nameOf(current)}` : undefined}
        >
          Transcription speed
        </Header>
      )}
    >
      {!gpu || !detected || !task ? (
        failed
          ? <Status type="warning">This could not be checked: {failed}</Status>
          : <Status type="loading">Checking</Status>
      ) : (
        <SpaceBetween size="m">
          <Box>
            {detected.gpus.length ? `Found here: ${detected.gpus.join(", ")}.` : "No graphics card was found."}{" "}
            Best for this computer: <strong>{nameOf(detected.recommended)}</strong>.
          </Box>
          {waiting && (
            <Alert
              type="success"
              header={`${nameOf(waiting)} is installed`}
              action={<Button loading={restarting} onClick={() => void restart()}>Restart backend now</Button>}
            >
              Restart the backend to use it.
            </Alert>
          )}
          <ul className="rows">
            {(detected.platform === "macos" ? MACOS : WINDOWS).map((r) => (
              <li key={r.id}>
                <div>
                  <SpaceBetween direction="horizontal" size="xs">
                    <Box variant="strong">{nameOf(r.id)}</Box>
                    {current === r.id && <Badge color="green">in use</Badge>}
                    {current !== r.id && r.automatic && <Badge>automatic</Badge>}
                    {current !== r.id && !r.automatic && !r.not && detected.recommended === r.id
                      && <Badge color="blue">best here</Badge>}
                    {r.not && <Badge>not available</Badge>}
                  </SpaceBetween>
                  <Box color="text-body-secondary">{r.about} {r.not ?? `${r.size}.`}</Box>
                </div>
                {!r.not && !r.automatic && current !== r.id && (
                  <Button
                    loading={running && asked === r.id}
                    disabled={running || !!waiting}
                    onClick={() => void install(r.id)}
                  >
                    Use {nameOf(r.id)}
                  </Button>
                )}
              </li>
            ))}
          </ul>
          {task.phase !== "idle" && (
            <SpaceBetween size="xs">
              <div aria-live="polite">
                <Status type={task.running ? "in-progress" : task.phase === "complete" ? "success" : "error"}>
                  {task.message || task.phase}
                </Status>
              </div>
              {task.progress_lines.length > 0 && (
                <ExpandableSection headerText="What the installer says">
                  <pre className="log">{task.progress_lines.slice(-30).join("\n")}</pre>
                </ExpandableSection>
              )}
            </SpaceBetween>
          )}
        </SpaceBetween>
      )}
    </Container>
  );
}
