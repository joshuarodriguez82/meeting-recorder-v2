"use client";

import Alert from "@cloudscape-design/components/alert";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { inDataFolder } from "@/lib/platform";
import { AppUpdates } from "./app-updates";
import { ArchiveStatus } from "./archive-status";
import { FolderField } from "@/components/common/folder-field";
import { NumberField, Out, SelectField, TextField, type SettingsProps } from "./fields";
import { ModelFields } from "./model-fields";

const WHISPER_MODELS = [
  { value: "tiny", label: "Tiny: fastest, least accurate" },
  { value: "base", label: "Base: the default" },
  { value: "small", label: "Small" },
  { value: "medium", label: "Medium" },
  { value: "turbo", label: "Turbo: as accurate as the largest, much faster" },
  { value: "large", label: "Large v3: most accurate, slowest" },
];

// Any other ISO code works too, set in config.env.
const LANGUAGES = [
  { value: "en", label: "English" },
  { value: "auto", label: "Detect automatically" },
  { value: "es", label: "Spanish" },
  { value: "fr", label: "French" },
  { value: "de", label: "German" },
  { value: "it", label: "Italian" },
  { value: "pt", label: "Portuguese" },
  { value: "nl", label: "Dutch" },
  { value: "ja", label: "Japanese" },
  { value: "zh", label: "Chinese" },
];

/** What the app needs before it can work, and where it keeps things. */
export function SetupTab({ settings, update, savedAt }: SettingsProps & { savedAt: number }) {
  const anthropic = settings.ai_provider !== "openai";
  return (
    <SpaceBetween size="l">
      <Container
        header={(
          <Header
            variant="h2"
            description={`Writes the summaries, action items and decisions. Keys stay on this computer, in ${inDataFolder("config.env")}.`}
          >
            AI provider
          </Header>
        )}
      >
        <SpaceBetween size="l">
          <ModelFields
            scope="main"
            choice={{
              provider: settings.ai_provider,
              baseUrl: settings.openai_base_url,
              model: settings.claude_model,
            }}
            onChange={(c) => update({
              ai_provider: c.provider, openai_base_url: c.baseUrl, claude_model: c.model,
            })}
            keyValue={anthropic ? settings.anthropic_api_key : settings.openai_api_key}
            onKey={(key) => update(anthropic ? { anthropic_api_key: key } : { openai_api_key: key })}
          />
          {anthropic && (
            <ExpandableSection headerText="How to get an Anthropic key">
              <ol className="steps">
                <li>Sign up at <Out href="https://console.anthropic.com">console.anthropic.com</Out>.</li>
                <li>Under Billing, buy $5 to $10 of credit. A full meeting costs about $0.05 on Haiku.</li>
                <li>
                  Go to <Out href="https://console.anthropic.com/settings/keys">API Keys</Out> and
                  click <strong>Create Key</strong>.
                </li>
                <li>Copy the key, which starts with sk-ant-api03-, and paste it above.</li>
              </ol>
            </ExpandableSection>
          )}
        </SpaceBetween>
      </Container>

      <Container
        header={(
          <Header variant="h2" description="Turns the recording into text, and tells the voices apart.">
            Transcription
          </Header>
        )}
      >
        <SpaceBetween size="l">
          <TextField
            label="HuggingFace token"
            constraint="Always needed. It is free, and tells the voices apart."
            secret
            value={settings.hf_token}
            onChange={(hf_token) => update({ hf_token })}
            placeholder="hf_..."
          />
          <ExpandableSection headerText="How to get a HuggingFace token">
            <ol className="steps">
              <li>Sign up at <Out href="https://huggingface.co/join">huggingface.co</Out>. It is free.</li>
              <li>
                Go to <Out href="https://huggingface.co/settings/tokens">Access Tokens</Out> and
                click <strong>Create new token</strong>. The type <strong>Read</strong> is enough.
                Copy it and paste it above.
              </li>
              <li>
                Accept the terms on both of these pages, with <strong>Agree and access repository</strong>:
                <ul className="steps">
                  <li>
                    <Out href="https://huggingface.co/pyannote/speaker-diarization-3.1">
                      pyannote/speaker-diarization-3.1
                    </Out>
                  </li>
                  <li>
                    <Out href="https://huggingface.co/pyannote/segmentation-3.0">
                      pyannote/segmentation-3.0
                    </Out>
                  </li>
                </ul>
                Without both, the first meeting you process fails with error 403.
              </li>
            </ol>
          </ExpandableSection>
          <Alert type="info">
            After saving a key or a token, restart the app. The first meeting you process then
            downloads the speech models once, about 200 MB.
          </Alert>
          <ColumnLayout columns={3}>
            <SelectField
              label="Whisper model"
              value={settings.whisper_model}
              onChange={(whisper_model) => update({ whisper_model })}
              options={WHISPER_MODELS}
            />
            <SelectField
              label="Spoken language"
              description="A wrong one gives fluent nonsense and no error."
              value={settings.whisper_language || "en"}
              onChange={(whisper_language) => update({ whisper_language })}
              options={LANGUAGES}
            />
            <NumberField
              label="Most speakers in a meeting"
              constraint="From 2 to 20."
              min={2}
              max={20}
              value={settings.max_speakers}
              onChange={(max_speakers) => update({ max_speakers })}
            />
          </ColumnLayout>
        </SpaceBetween>
      </Container>

      <Container header={<Header variant="h2">Folders</Header>}>
        <SpaceBetween size="l">
          <FolderField
            label="Recordings folder"
            description="Where recordings, transcripts and the client list are kept."
            constraint={(
              <>
                Use a folder on this computer. One that Google Drive or OneDrive syncs can hold up a
                recording while it is being written. Meetings already there stay where they are.
                Restart the app after changing it.
              </>
            )}
            value={settings.recordings_dir}
            onChange={(recordings_dir) => update({ recordings_dir })}
          />
          <FolderField
            label="Cloud mirror (optional)"
            description="A network or cloud folder that gets the text of each processed meeting, in a folder per client."
            constraint={(
              <>
                Copies the transcript, summary, action items, decisions and requirements, never the
                audio. Meetings without a client go to Unfiled. A folder set for a client in Clients
                is used instead of this one. Empty is off.
              </>
            )}
            value={settings.cloud_mirror_dir || ""}
            onChange={(cloud_mirror_dir) => update({ cloud_mirror_dir })}
            placeholder="Off"
          />
          <FolderField
            label="Session archive (optional)"
            description="A folder your own iCloud, OneDrive or Google Drive keeps the same on all your computers, so each has the same meetings."
            constraint="It has to exist already. Only the text is copied, never the audio. Empty is off."
            value={settings.session_archive_dir || ""}
            onChange={(session_archive_dir) => update({ session_archive_dir })}
            placeholder="Off"
          />
          <ArchiveStatus savedAt={savedAt} />
        </SpaceBetween>
      </Container>

      <AppUpdates />
    </SpaceBetween>
  );
}
