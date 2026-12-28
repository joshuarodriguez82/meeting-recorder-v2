"use client";

import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import { inDataFolder } from "@/lib/platform";
import { shortDate } from "@/lib/short-date";
import { counted } from "@/lib/table-prefs";
import { Status } from "@/components/common/status";
import { useBackendAccess } from "./backend-access";
import { useLoaded } from "@/lib/use-loaded";
import { CopyField } from "./fields";

type Info = Awaited<ReturnType<typeof api.getExtensionInfo>>;

const INSTALL = "Install or update extension files";

function State({ info }: { info: Info }) {
  switch (info.status) {
    case "up_to_date":
      return <Status type="success">Up to date</Status>;
    case "update_available":
      return (
        <Alert type="warning" header="Chrome has an older extension">
          The one last used, {info.last_seen_version}, is older than the version this app
          ships, {info.bundled_version}. Click <strong>{INSTALL}</strong>, then follow
          &quot;After an update&quot; below.
        </Alert>
      );
    case "unknown_version":
      return (
        <Alert type="warning" header="Chrome has a very old extension">
          The one last used does not say its version, as those before 1.2.0. Update it below.
        </Alert>
      );
    case "never_posted":
      return <Status type="stopped">The extension has not sent anything yet. Set it up as below.</Status>;
    default:
      return <Status type="info">This build has no extension with it, so there is nothing to compare.</Status>;
  }
}

/** Brings Outlook's calendar and Teams' activity from the user's own
 *  Chrome, where Microsoft lets them be read. */
export function ChromeExtension() {
  const { data: info, loading, again } = useLoaded(api.getExtensionInfo);
  const { url, token } = useBackendAccess();
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);

  const install = async () => {
    setBusy(true);
    setSaid(null);
    try {
      const res = await api.installExtensionFiles();
      setSaid({ ok: true, text: `Wrote ${counted(res.file_count, ["file", "files"])} to ${res.path}` });
      await again();
    } catch (e) {
      setSaid({ ok: false, text: `The files were not written: ${e instanceof Error ? e.message : e}` });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Sends today's Outlook calendar and Teams activity here from your own Chrome. Use it where the app can't read your calendar itself."
        >
          Chrome extension
        </Header>
      )}
    >
      <SpaceBetween size="l">
        <KeyValuePairs
          columns={2}
          items={[
            { label: "Version with this app", value: loading ? "…" : info?.bundled_version ?? "Unavailable" },
            {
              label: "Last used",
              value: loading ? "…" : !info?.last_seen_at ? "Never"
                : `${info.last_seen_version ?? "Before 1.2.0"}, ${shortDate(info.last_seen_at)}`,
            },
          ]}
        />
        {info && <State info={info} />}
        <SpaceBetween size="xs">
          <Button loading={busy} iconName="download" onClick={() => void install()}>{INSTALL}</Button>
          <div aria-live="polite">
            {said && <Status type={said.ok ? "success" : "error"}>{said.text}</Status>}
          </div>
        </SpaceBetween>
        {info?.install_path && (
          <CopyField
            label="Folder to load in Chrome"
            constraint="It stays the same for every version, so Chrome has to be pointed at it only once."
            value={info.install_path}
          />
        )}
        <CopyField
          label="Backend URL"
          constraint="Stays the same, unless another program has port 17645."
          value={url}
        />
        <CopyField
          label="Extension token"
          constraint={`Stays the same too. To get a new one, delete ${inDataFolder("extension-token")} and restart the app.`}
          secret
          value={token}
        />
        <ExpandableSection headerText="Setting it up the first time">
          <ol className="steps">
            <li>Click <strong>{INSTALL}</strong> above.</li>
            <li>
              In Chrome, open <Box variant="code" display="inline">chrome://extensions</Box> and turn
              on <strong>Developer mode</strong>, top right.
            </li>
            <li>Click <strong>Load unpacked</strong> and pick the folder shown above.</li>
            <li>Pin the Meeting Recorder icon to the toolbar.</li>
            <li>
              Click the icon, then <strong>Settings</strong>. Paste the backend URL and the token, and
              click <strong>Save</strong>.
            </li>
            <li>For a new briefing at any time, click the icon, then <strong>Capture &amp; Send</strong>.</li>
          </ol>
        </ExpandableSection>
        <ExpandableSection headerText="After an update">
          <ol className="steps">
            <li>Click <strong>{INSTALL}</strong> above. The new files go into the folder shown.</li>
            <li>
              In <Box variant="code" display="inline">chrome://extensions</Box>, click <strong>Reload</strong> on
              the Meeting Recorder card.
            </li>
            <li>
              Look at the version on the card. If it is still the old one, Chrome loaded the extension
              from another folder: remove the card, click <strong>Load unpacked</strong> and pick the
              folder shown above.
            </li>
          </ol>
        </ExpandableSection>
      </SpaceBetween>
    </Container>
  );
}
