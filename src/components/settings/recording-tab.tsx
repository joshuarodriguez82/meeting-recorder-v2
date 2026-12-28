"use client";

import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api } from "@/lib/api";
import { provider } from "@/lib/ai-providers";
import { isMac } from "@/lib/platform";
import { CopilotCost } from "./copilot-cost";
import { NumberField, SelectField, SwitchField, type SettingsProps } from "./fields";
import { Graphics } from "./graphics";
import { ModelFields } from "./model-fields";
import { PromptLibrary, type PromptCalls } from "./prompt-library";

const MODES: PromptCalls = {
  load: api.getCopilotModes,
  save: api.putCopilotMode,
  remove: api.deleteCopilotMode,
  reset: api.resetCopilotMode,
};
const TYPES: PromptCalls = {
  load: api.getCopilotMeetingTypes,
  save: api.putCopilotMeetingType,
  remove: api.deleteCopilotMeetingType,
  reset: api.resetCopilotMeetingType,
};
const PROMPT_HELP = "Only the role and the topic. How to answer is added after this by the app.";

/** What happens during a recording and right after it. */
export function RecordingTab({ settings, update }: SettingsProps) {
  const mac = isMac();
  return (
    <SpaceBetween size="l">
      <Container header={<Header variant="h2">During a recording</Header>}>
        <SpaceBetween size="l">
          <SwitchField
            label="Live transcription during recording"
            description="Shows what is being said as you record. Turn it off on a slow computer. The full transcript is made after the recording either way."
            checked={settings.live_transcription_enabled}
            onChange={(live_transcription_enabled) => update({ live_transcription_enabled })}
          />
          <SwitchField
            label="Fast live transcript"
            description="Shows a sentence 1 to 3 seconds after it is said, instead of every 15 seconds. Turn it off only if the live transcript goes wrong."
            checked={settings.live_vad_enabled}
            onChange={(live_vad_enabled) => update({ live_vad_enabled })}
          />
          <SwitchField
            label="Tell speakers apart in the live transcript"
            description="Labels each voice on the call as you record. It has little to go by, so it can split one person in two or guess a wrong name. The full transcript is not affected."
            checked={settings.live_speaker_split_enabled}
            onChange={(live_speaker_split_enabled) => update({ live_speaker_split_enabled })}
          />
          <NumberField
            label="Auto-screenshot during recording"
            description="Takes a picture of the screen every so many minutes, for the summary to use. None is taken while the screen is locked."
            constraint="From 0 to 60 minutes. 0 is off. Try 3."
            min={0}
            max={60}
            value={settings.auto_screenshot_interval_minutes}
            onChange={(v) => update({ auto_screenshot_interval_minutes: v })}
          />
          <SwitchField
            label="Live Co-Pilot"
            description="Suggests questions, risks and follow-ups while you talk. Needs live transcription, and costs about 3 cents an hour on Claude Haiku 5.5."
            checked={settings.live_copilot_enabled}
            onChange={(live_copilot_enabled) => update({ live_copilot_enabled })}
          />
        </SpaceBetween>
      </Container>

      {settings.live_copilot_enabled && <Copilot settings={settings} update={update} />}

      <Container
        header={(
          <Header
            variant="h2"
            description="Catches a recording you forgot about. You are warned in the app and by a notification. A stopped recording is saved and processed as usual. 0 turns a line off."
          >
            Auto-stop
          </Header>
        )}
      >
        <div className="field-grid">
          <NumberField
            label="Warn after silence (minutes)"
            constraint="Usually 5."
            min={0}
            max={120}
            value={settings.silence_warn_min}
            onChange={(silence_warn_min) => update({ silence_warn_min })}
          />
          <NumberField
            label="Stop after silence (minutes)"
            constraint="Usually off."
            min={0}
            max={120}
            value={settings.silence_stop_min}
            onChange={(silence_stop_min) => update({ silence_stop_min })}
          />
          <NumberField
            label="Warn after the meeting's end (minutes)"
            constraint="Usually 5. For recordings started from the calendar."
            min={0}
            max={120}
            value={settings.overrun_warn_min}
            onChange={(overrun_warn_min) => update({ overrun_warn_min })}
          />
          <NumberField
            label="Stop after the meeting's end (minutes)"
            constraint="Usually off. For recordings started from the calendar."
            min={0}
            max={120}
            value={settings.overrun_stop_min}
            onChange={(overrun_stop_min) => update({ overrun_stop_min })}
          />
          <NumberField
            label="Longest recording (hours)"
            constraint="Usually 4. Leave this one on."
            min={0}
            max={24}
            value={settings.hard_cap_hours}
            onChange={(hard_cap_hours) => update({ hard_cap_hours })}
          />
        </div>
      </Container>

      <Container header={<Header variant="h2">After a recording</Header>}>
        <SpaceBetween size="l">
          <SwitchField
            label="Process automatically"
            description="Makes the transcript, summary, action items, requirements and decisions as soon as you stop."
            checked={settings.auto_process_after_stop}
            onChange={(auto_process_after_stop) => update({ auto_process_after_stop })}
          />
          <SwitchField
            label="Draft a follow-up email"
            description={`Makes a draft to the people in the meeting, in ${mac ? "Mail or Outlook for Mac" : "Outlook"}. Nothing is sent.`}
            checked={settings.auto_follow_up_email}
            onChange={(auto_follow_up_email) => update({ auto_follow_up_email })}
          />
          <SwitchField
            label="Echo cancellation (experimental)"
            description="For calls on speakers instead of a headset, where the others' voices come back through your microphone and show up under your name. If the result looks wrong, the original sound is used."
            checked={settings.echo_cancellation_enabled}
            onChange={(echo_cancellation_enabled) => update({ echo_cancellation_enabled })}
          />
          <SelectField
            label="Speaker identification runs on"
            description="Automatic is the fastest. Pick the processor if recordings go missing a few seconds after you stop: on some computers the graphics card fails when it does two things at once."
            value={settings.diarization_device || "auto"}
            onChange={(diarization_device) => update({ diarization_device })}
            options={[
              { value: "auto", label: "Automatic" },
              { value: "cpu", label: "Processor (CPU)" },
              { value: "cuda", label: "NVIDIA graphics card (CUDA)" },
            ]}
          />
        </SpaceBetween>
      </Container>

      <Container header={<Header variant="h2">Before a meeting, and at start-up</Header>}>
        <SpaceBetween size="l">
          <SwitchField
            label="Write a brief before each meeting"
            description="From your earlier meetings with that client, with a notification when it is ready. Costs one AI request for each meeting."
            checked={settings.auto_prep_brief_enabled}
            onChange={(auto_prep_brief_enabled) => update({ auto_prep_brief_enabled })}
          />
          {settings.auto_prep_brief_enabled && (
            <NumberField
              label="Minutes before the meeting"
              constraint="From 1 to 120."
              min={1}
              max={120}
              value={settings.auto_prep_brief_lead_min}
              onChange={(auto_prep_brief_lead_min) => update({ auto_prep_brief_lead_min })}
            />
          )}
          <SwitchField
            label="Today page"
            description="Opens the app on a page made from your daily Microsoft 365 Copilot briefing. Turn it on only if you have such a scheduled prompt."
            checked={settings.today_view_enabled}
            onChange={(today_view_enabled) => update({ today_view_enabled })}
          />
          <SwitchField
            label={mac ? "Open when you log in" : "Open when Windows starts"}
            checked={settings.launch_on_startup}
            onChange={(launch_on_startup) => update({ launch_on_startup })}
          />
        </SpaceBetween>
      </Container>

      <Graphics />
    </SpaceBetween>
  );
}

/** The Co-Pilot's own settings, while it is on. */
function Copilot({ settings, update }: SettingsProps) {
  const own = !!(settings.live_ai_provider || "").trim();
  const anthropic = settings.live_ai_provider !== "openai";
  return (
    <SpaceBetween size="l">
      <Container
        header={(
          <Header
            variant="h2"
            description="It looks at the call many times an hour, so a cheaper or local model can do that while summaries stay with the main one."
          >
            Co-Pilot model
          </Header>
        )}
      >
        <SpaceBetween size="l">
          <SwitchField
            label="Use a different model for the Co-Pilot"
            description="Off uses the AI provider from Setup."
            checked={own}
            onChange={(on) => update(on ? {
              live_ai_provider: "anthropic",
              live_openai_base_url: "",
              live_claude_model: settings.live_claude_model || provider("anthropic").models[0].value,
            } : {
              live_ai_provider: "",
              live_claude_model: "",
              live_openai_api_key: "",
              live_openai_base_url: "",
              live_anthropic_api_key: "",
            })}
          />
          {own && (
            <ModelFields
              scope="live"
              choice={{
                provider: settings.live_ai_provider,
                baseUrl: settings.live_openai_base_url,
                model: settings.live_claude_model,
              }}
              onChange={(c) => update({
                live_ai_provider: c.provider, live_openai_base_url: c.baseUrl, live_claude_model: c.model,
              })}
              keyValue={anthropic ? settings.live_anthropic_api_key : settings.live_openai_api_key}
              onKey={(key) => update(anthropic
                ? { live_anthropic_api_key: key } : { live_openai_api_key: key })}
              keyNote={anthropic ? "Empty uses the key from Setup." : undefined}
              modelNote="Pick one, or type the id of any other. Empty uses the main model, if it is from the same service."
            />
          )}
        </SpaceBetween>
      </Container>
      <CopilotCost settings={settings} update={update} />
      <Container
        header={(
          <Header variant="h2" description="Told to the Co-Pilot every time it looks. It helps most with a small or local model.">
            What the Co-Pilot should know
          </Header>
        )}
      >
        <FormField
          label="Your role and this engagement"
          constraintText="Stays until you change it, so update it when you move to other work."
          stretch
        >
          <Textarea
            value={settings.copilot_custom_context || ""}
            onChange={({ detail }) => update({ copilot_custom_context: detail.value })}
            placeholder="e.g. Moving a US healthcare client with 800 agents from Genesys to Amazon Connect. Patient data rules decide every choice. Watch for extra work around Salesforce screen pops."
            rows={5}
          />
        </FormField>
      </Container>
      <PromptLibrary
        id="copilot-modes"
        title="Co-Pilot modes"
        description="Who the Co-Pilot acts for. You pick one on the Co-Pilot during a recording."
        noun={["mode", "modes"]}
        calls={MODES}
        nameExample="e.g. Engineering Lead"
        promptHelp={PROMPT_HELP}
      />
      <PromptLibrary
        id="copilot-types"
        title="Co-Pilot meeting types"
        description="What kind of meeting it is. It works with every mode."
        noun={["meeting type", "meeting types"]}
        calls={TYPES}
        nameExample="e.g. Quarterly Business Review"
        promptHelp={PROMPT_HELP}
      />
    </SpaceBetween>
  );
}
