"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Tabs from "@cloudscape-design/components/tabs";
import { api, type SessionSummary, type Settings } from "@/lib/api";
import { needsAddress } from "@/lib/ai-providers";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { toast } from "@/lib/notify";
import { Alerted } from "@/components/common/alerted";
import { Status } from "@/components/common/status";
import { AppearanceTab } from "@/components/settings/appearance-tab";
import { DataTab } from "@/components/settings/data-tab";
import { useLoaded } from "@/lib/use-loaded";
import { HubConnection } from "@/components/settings/hub-connection";
import { IntegrationsTab } from "@/components/settings/integrations-tab";
import { RecordingTab } from "@/components/settings/recording-tab";
import { isSettingsTab, SETTINGS_TABS, type SettingsTab } from "@/lib/settings-tabs";
import { SetupTab } from "@/components/settings/setup-tab";

interface Props {
  /** The tab to open on, from a link. */
  startTab?: string;
  /** Some settings change the app's own frame, such as the Today page. */
  onSaved?: () => void;
  sessions?: SessionSummary[];
  clients?: string[];
  onOpenSession?: OpenMeeting;
}

export function SettingsView(props: Props) {
  const { data, error, loading, again } = useLoaded(api.getSettings);
  if (data) return <Form loaded={data} {...props} />;
  if (!error) return <Status type="loading">Loading settings</Status>;
  return (
    <SpaceBetween size="s">
      <Alerted header="Settings could not be loaded">
        {error instanceof Error ? error.message : String(error)}
      </Alerted>
      <Button loading={loading} onClick={() => void again()}>Try again</Button>
    </SpaceBetween>
  );
}

function Form({ loaded, startTab, onSaved, sessions, clients, onOpenSession }: Props & { loaded: Settings }) {
  const [settings, setSettings] = useState(loaded);
  const [saved, setSaved] = useState(loaded);
  const [saving, setSaving] = useState(false);
  // Goes up with every save. The archive's numbers follow it.
  const [saves, setSaves] = useState(0);
  const [tab, setTab] = useState<SettingsTab>(isSettingsTab(startTab) ? startTab : "setup");
  // The hub keeps its own form, since its token goes to the keychain.
  const hubSave = useRef<(() => Promise<string | null>) | null>(null);
  const registerHubSave = useCallback(
    (fn: (() => Promise<string | null>) | null) => { hubSave.current = fn; }, []);

  // Or a tab would open where the last one was scrolled to.
  useEffect(() => { window.scrollTo(0, 0); }, [tab]);

  const update = useCallback(
    (changes: Partial<Settings>) => setSettings((now) => ({ ...now, ...changes })), []);
  const changed = JSON.stringify(settings) !== JSON.stringify(saved);

  const save = async () => {
    if (needsAddress({ provider: settings.ai_provider, baseUrl: settings.openai_base_url })) {
      toast.error("Not saved: your AI service needs its base URL. Enter it in Setup.");
      return;
    }
    if (settings.live_copilot_enabled && needsAddress({
      provider: settings.live_ai_provider, baseUrl: settings.live_openai_base_url,
    })) {
      toast.error("Not saved: the Co-Pilot's AI service needs its base URL. Enter it in Recording & Co-Pilot.");
      return;
    }
    setSaving(true);
    try {
      await api.saveSettings(settings);
      setSaved(settings);
      const hub = hubSave.current ? await hubSave.current() : null;
      if (hub && hub !== "ok") {
        toast.error(`Settings saved, but Context Hub did not connect: ${hub}`);
      } else {
        toast.success(hub === "ok"
          ? "Settings saved and Context Hub connected."
          : "Settings saved. Restart for API/model changes to take effect.");
      }
      onSaved?.();
      setSaves((n) => n + 1);
    } catch (e) {
      toast.error(`Save failed: ${e instanceof Error ? e.message : e}`);
    } finally {
      setSaving(false);
    }
  };

  const props = { settings, update };
  const content: Record<SettingsTab, ReactNode> = {
    setup: <SetupTab {...props} savedAt={saves} />,
    integrations: (
      <SpaceBetween size="l">
        <HubConnection
          onRegisterSave={registerHubSave}
          sessions={sessions}
          clients={clients}
          onOpenSession={onOpenSession}
          onSessionsChanged={onSaved}
        />
        {tab === "integrations" && <IntegrationsTab {...props} />}
      </SpaceBetween>
    ),
    recording: <RecordingTab {...props} />,
    data: <DataTab {...props} />,
    appearance: <AppearanceTab />,
  };
  return (
    <div className="settings">
      <Tabs
        ariaLabel="Settings"
        activeTabId={tab}
        onChange={({ detail }) => setTab(detail.activeTabId as SettingsTab)}
        tabs={SETTINGS_TABS.map((t) => ({
          ...t,
          content: content[t.id],
          // The hub's form stays, so that what was typed is not lost and
          // Save settings can save it from any tab.
          ...(t.id === "integrations" ? { contentRenderStrategy: "eager" as const } : {}),
        }))}
      />
      {/* Appearance applies as you click, so it has nothing to save. */}
      {(tab !== "appearance" || changed) && (
        <div className="save-bar">
          {changed && <Box color="text-body-secondary">Unsaved changes</Box>}
          <Button variant="primary" loading={saving} onClick={() => void save()}>Save settings</Button>
        </div>
      )}
    </div>
  );
}
