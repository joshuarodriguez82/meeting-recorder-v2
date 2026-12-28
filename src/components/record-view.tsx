"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Toggle from "@cloudscape-design/components/toggle";
import { api, type Meeting, type SessionSummary } from "@/lib/api";
import { captureWarningTitle } from "@/lib/capture-warning";
import { clock } from "@/lib/elapsed";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import {
  refreshRecordingStatus, suppressWatchdogForNewRecording, useRecordingStatus,
} from "@/lib/recording-status";
import { suggestClient } from "@/lib/suggest-client";
import { isOver, meetingKey } from "@/lib/upcoming";
import { BriefPanel } from "@/components/record/brief-panel";
import { CallNotes } from "@/components/record/call-notes";
import { CaptureMeters } from "@/components/record/capture-meters";
import { CoPilotPanel } from "@/components/record/copilot-panel";
import { DetailsFields } from "@/components/record/details-fields";
import { DeviceFields } from "@/components/record/device-fields";
import { FindPanel } from "@/components/record/find-panel";
import { InvitePanel } from "@/components/record/invite-panel";
import { Readiness } from "@/components/record/readiness";
import { RecapPanel, useRecap } from "@/components/record/recap-panel";
import { ScreenChoice, ShotsPanel } from "@/components/record/shots-panel";
import { TranscriptPanel } from "@/components/record/transcript-panel";
import { Upcoming } from "@/components/record/upcoming";
import { useCalendar } from "@/components/record/use-calendar";
import { useDevices } from "@/components/record/use-devices";
import { useLiveTranscript } from "@/components/record/use-live-transcript";
import { useRecordForm } from "@/components/record/use-record-form";
import { useScreenshots } from "@/components/record/use-screenshots";

interface Props {
  sessions: SessionSummary[];
  clients: string[];
  projectsByClient: Record<string, string[]>;
  meetings: Meeting[];
  meetingsLoading: boolean;
  /** A stop is on its way, from here or from the top bar. */
  stopping: boolean;
  onStop: () => Promise<void>;
  onSessionsChanged: () => void;
  onOpenSession: OpenMeeting;
  onRefreshCalendar: (silent?: boolean) => void;
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** A client typed here for the first time is kept, even when this
 *  recording is deleted later. One that is known has a folder to lose. */
async function rememberClient(name: string) {
  const known = Object.entries(await api.getClientConfigs())
    .flatMap(([key, c]) => [key, c.display_name ?? ""]);
  if (known.some((k) => k.trim().toLowerCase() === name.toLowerCase())) return;
  await api.setClientConfig(name, { export_folder: "" });
}

/** The Co-Pilot's switch. It can be flipped during a call, which the rest
 *  of Settings can't. */
function useCopilotSwitch() {
  const [on, setOn] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let live = true;
    api.getSettings()
      .then((s) => { if (live) setOn(!!s.live_copilot_enabled); })
      .catch(() => {});
    return () => { live = false; };
  }, []);
  const flip = async (next: boolean) => {
    setOn(next);
    setSaving(true);
    try {
      await api.setLiveCopilotEnabled(next);
      toast.success(next ? "Co-Pilot on" : "Co-Pilot off");
    } catch (e) {
      setOn(!next);
      toast.error(`The Co-Pilot was not changed: ${message(e)}`);
    } finally {
      setSaving(false);
    }
  };
  return { on, saving, flip };
}

/** Start a recording, and follow it while it runs. */
export function RecordView({
  sessions, clients, projectsByClient, meetings, meetingsLoading, stopping,
  onStop, onSessionsChanged, onOpenSession, onRefreshCalendar,
}: Props) {
  // Only ever read from the backend's own answer, which the top bar
  // reads too. See lib/recording-status.
  const { status, reachable } = useRecordingStatus();
  const recording = !!status?.is_recording;
  const elapsed = status?.duration_s ?? 0;

  const [recorded, setRecorded] = useState<{ id: string; name: string } | null>(null);
  const ended = useCallback((id: string, name: string) => {
    setRecorded({ id, name });
    onSessionsChanged();
  }, [onSessionsChanged]);
  const form = useRecordForm(status, ended);
  const devices = useDevices(recording);
  const calendar = useCalendar(meetings, onRefreshCalendar);
  const transcript = useLiveTranscript(recording);
  const screenshots = useScreenshots(recording);
  const recap = useRecap(recording);
  const copilot = useCopilotSwitch();

  const [invite, setInvite] = useState<{ meeting: Meeting } | null>(null);
  const [brief, setBrief] = useState<{ meeting: Meeting } | null>(null);
  const [notes, setNotes] = useState<object | null>(null);
  // Not for the next recording, which starts with its notes closed.
  const [notesFor, setNotesFor] = useState(recording);
  if (notesFor !== recording) {
    setNotesFor(recording);
    setNotes(null);
  }

  // One request at a time: a second click got an error for a recording
  // that was fine.
  const [switching, setSwitching] = useState(false);
  const start = async () => {
    setSwitching(true);
    form.starting();
    const { details, invite: from } = form;
    try {
      const { session_id } = await api.startRecording({
        mic_device_index: devices.mic?.index ?? null,
        output_device_index: devices.roomMode ? null : devices.speaker?.index ?? null,
        meeting_name: details.display_name || `${new Date().toISOString().slice(0, 10)} Meeting`,
        template: details.template,
        client: details.client,
        project: details.project,
        attendees: from.attendees,
        organizer: from.organizer,
        scheduled_end_iso: from.scheduledEnd ?? undefined,
        conference_room_mode: devices.roomMode,
      });
      // The shell restarts a backend that does not answer. Not now: it may
      // be busy recording, and this meeting can't be held again.
      suppressWatchdogForNewRecording();
      refreshRecordingStatus();
      setRecorded(null);
      toast.success("Recording started", { description: `Session ${session_id}` });
      const client = details.client.trim();
      if (client) {
        rememberClient(client).catch((e) => console.warn("The new client was not saved", e));
      }
    } catch (e) {
      form.notStarted();
      toast.error(`The recording did not start: ${message(e)}`);
    } finally {
      setSwitching(false);
    }
  };
  const stop = async () => {
    setSwitching(true);
    try {
      await form.flush();
      await onStop();
    } finally {
      setSwitching(false);
    }
  };

  const use = (m: Meeting) => {
    const client = form.hasOwnClient() ? null : suggestClient(m.attendees ?? [], sessions);
    form.use(m, client);
    toast.info(`Filled in from ${m.subject}`, {
      description: client ? `Client: ${client}, from past meetings` : undefined,
    });
    // The form is above the list, with Start in it.
    window.scrollTo(0, 0);
  };

  const fields = <DetailsFields form={form} clients={clients} projectsByClient={projectsByClient} />;
  const live = useMemo(() => transcript.enabled && (
    <TranscriptPanel segments={transcript.segments} connected={transcript.connected} />
  ), [transcript]);

  return (
    <ContentLayout
      header={recording ? (
        <Header
          variant="h1"
          description={`${clock(elapsed)} so far`}
          actions={(
            <SpaceBetween direction="horizontal" size="xs" alignItems="center">
              <Toggle
                checked={copilot.on}
                disabled={copilot.saving}
                onChange={({ detail }) => void copilot.flip(detail.checked)}
              >
                Co-Pilot
              </Toggle>
              <Button iconName="edit" onClick={() => setNotes({})}>Call notes</Button>
              <Button loading={screenshots.busy} onClick={() => void screenshots.take()}>
                {screenshots.shots.length ? `Screenshot (${screenshots.shots.length})` : "Screenshot"}
              </Button>
              <Button loading={recap.busy} onClick={() => void recap.make()}>Recap</Button>
              <Button variant="primary" loading={stopping || switching} onClick={() => void stop()}>Stop</Button>
            </SpaceBetween>
          )}
        >
          {form.details.display_name || "Recording"}
        </Header>
      ) : (
        <Header variant="h1" description={navView("record")?.description}>Record</Header>
      )}
    >
      <SpaceBetween size="l">
        {recording ? (
          <SpaceBetween size="l">
            {status?.capture_warning && (
              // Read out at once: Cloudscape's own is not.
              <div role="alert">
                <Alert type="error" header={captureWarningTitle(status.capture_warning_code)}>
                  {status.capture_warning}
                </Alert>
              </div>
            )}
            {(status?.warnings ?? []).map((w) => (
              <Alert key={w.code} type="warning">{w.message}</Alert>
            ))}
            <Container><CaptureMeters status={status} /></Container>
            <RecapPanel {...recap} />
            {(live || copilot.on) && (
              <div className="side-by-side">
                {live}
                {copilot.on && <CoPilotPanel />}
              </div>
            )}
            <FindPanel segments={transcript.segments} />
            <ShotsPanel shots={screenshots.shots} folder={screenshots.folder} />
            <Container
              header={(
                <Header variant="h2" description="Saved to this recording as you type.">
                  Meeting details
                </Header>
              )}
            >
              {fields}
            </Container>
          </SpaceBetween>
        ) : (
          <SpaceBetween size="l">
            {recorded && (
              <Alert
                type="success"
                dismissible
                onDismiss={() => setRecorded(null)}
                header={`Recorded: ${recorded.name || "Untitled meeting"}`}
                action={<Button onClick={() => onOpenSession(recorded.id)}>Open meeting</Button>}
              >
                Open it to transcribe and summarize it, or to see how far that is.
              </Alert>
            )}
            <Container
              header={(
                <Header
                  variant="h2"
                  actions={(
                    <Button variant="primary" iconName="microphone" loading={switching} onClick={() => void start()}>
                      Start recording
                    </Button>
                  )}
                >
                  New recording
                </Header>
              )}
            >
              <SpaceBetween size="l">
                {fields}
                <DeviceFields devices={devices} />
                <Readiness devices={devices} reachable={reachable} calendar={calendar.state} />
              </SpaceBetween>
            </Container>
          </SpaceBetween>
        )}
        <Upcoming
          meetings={meetings}
          loading={meetingsLoading}
          calendar={calendar}
          recording={recording}
          openKey={invite && meetingKey(invite.meeting)}
          onOpen={(meeting) => setInvite({ meeting })}
          onUse={use}
          onBrief={(meeting) => setBrief({ meeting })}
          onRefresh={() => onRefreshCalendar(false)}
        />
      </SpaceBetween>

      {invite && (
        <InvitePanel
          asked={invite}
          onClose={() => setInvite(null)}
          actions={!isOver(invite.meeting) && !recording && (
            <SpaceBetween direction="horizontal" size="xs">
              <Button onClick={() => use(invite.meeting)}>Use for recording</Button>
              <Button onClick={() => setBrief({ meeting: invite.meeting })}>Write a brief</Button>
            </SpaceBetween>
          )}
        />
      )}
      {brief && (
        <BriefPanel
          key={meetingKey(brief.meeting)}
          asked={brief}
          sessions={sessions}
          recording={recording}
          onClose={() => setBrief(null)}
          onOpenSession={onOpenSession}
          onUse={(m, client, project) => {
            form.use(m, client || null, project);
            toast.info(`Filled in from ${m.subject}`);
            window.scrollTo(0, 0);
          }}
        />
      )}
      {recording && form.activeId && (
        <CallNotes
          key={form.activeId}
          sessionId={form.activeId}
          open={notes}
          onClose={() => setNotes(null)}
          elapsedS={elapsed}
        />
      )}
      <ScreenChoice {...screenshots} />
    </ContentLayout>
  );
}
