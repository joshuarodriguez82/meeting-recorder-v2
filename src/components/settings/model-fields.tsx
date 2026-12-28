"use client";

import { useEffect, useState, type ReactNode } from "react";
import Alert from "@cloudscape-design/components/alert";
import Autosuggest from "@cloudscape-design/components/autosuggest";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api } from "@/lib/api";
import {
  needsAddress, openRouterModels, provider, PROVIDERS, providerOf, switchTo,
  type AiChoice, type Model, type ProviderId,
} from "@/lib/ai-providers";
import { Out, SelectField, TextField } from "./fields";

type Scope = "main" | "live";

/** The models the service has now, or the ones this app knows of. */
function useModels(id: ProviderId, choice: AiChoice, scope: Scope): Model[] {
  const { provider: kind, baseUrl } = choice;
  // With what was asked for, so another service's list is never shown.
  const asked = `${id} ${baseUrl}`;
  const [found, setFound] = useState<{ asked: string; models: Model[] }>({ asked: "", models: [] });
  useEffect(() => {
    if (id === "custom" && !baseUrl) return;
    let gone = false;
    // The address can still be being typed.
    const timer = setTimeout(() => {
      (id === "openrouter"
        ? api.getFreeModels("openrouter")
        : api.getAvailableModels(kind || "anthropic", baseUrl || undefined, scope))
        .then(({ models }) => { if (!gone) setFound({ asked, models: models ?? [] }); }, () => {});
    }, 400);
    return () => { gone = true; clearTimeout(timer); };
  }, [id, kind, baseUrl, scope, asked]);

  const live = found.asked === asked ? found.models : [];
  if (id === "openrouter") return openRouterModels(live);
  return live.length ? live : provider(id).models;
}

const ABOUT: Record<ProviderId, ReactNode> = {
  anthropic: "The best results. A meeting usually costs a cent or less with Haiku.",
  groq: "Free with generous limits, and very fast.",
  gemini: "Free, with a daily limit that is fine for one person.",
  openrouter: "The free models allow about 50 requests a day.",
  ollama: (
    <>
      Nothing leaves your computer and there is no key. Install it from{" "}
      <Out href="https://ollama.com/download">ollama.com</Out>, then run{" "}
      <Box variant="code" display="inline">ollama pull llama3.1</Box> before you save.
    </>
  ),
  custom: "Such as LM Studio, vLLM, LocalAI or Together.ai.",
};

/** Which AI service, with its key, its address and the model. */
export function ModelFields({ scope, choice, onChange, keyValue, onKey, keyNote, modelNote }: {
  scope: Scope;
  choice: AiChoice;
  onChange: (choice: AiChoice) => void;
  /** The key for the service chosen. */
  keyValue: string;
  onKey: (key: string) => void;
  keyNote?: ReactNode;
  modelNote?: ReactNode;
}) {
  const id = providerOf(choice);
  const models = useModels(id, choice, scope);
  const { key } = provider(id);
  return (
    <SpaceBetween size="l">
      <SelectField
        label="AI provider"
        description={ABOUT[id]}
        value={id}
        onChange={(to) => onChange(switchTo(to as ProviderId, choice))}
        options={PROVIDERS.map((p) => ({ value: p.id, label: p.label }))}
      />
      {key && (
        <TextField
          label={key.label}
          constraint={(
            <>
              {key.from && <>Get one at <Out href={key.from}>{new URL(key.from).hostname}</Out>. </>}
              {keyNote}
            </>
          )}
          secret
          value={keyValue}
          onChange={onKey}
          placeholder={key.looksLike}
        />
      )}
      {(id === "ollama" || id === "custom") && (
        <TextField
          label="Base URL"
          constraint={id === "ollama"
            ? "Change it only if Ollama runs on another port."
            : "It has to end in /v1 and offer /chat/completions."}
          error={needsAddress(choice) ? "Needed before you can save." : undefined}
          value={choice.baseUrl}
          onChange={(baseUrl) => onChange({ ...choice, baseUrl })}
          placeholder={provider(id).base || "https://ai.example.com/v1"}
        />
      )}
      <FormField label="Model" constraintText={modelNote ?? "Pick one, or type the id of any other."}>
        <Autosuggest
          value={choice.model}
          onChange={({ detail }) => onChange({ ...choice, model: detail.value })}
          options={models.map((m) => ({ value: m.value, label: m.label }))}
          enteredTextLabel={(v) => `Use "${v}"`}
          placeholder={provider(id).models[0]?.value ?? "The model's id"}
          empty="No list from this service. Type the model's id."
          disableBrowserAutocorrect
        />
      </FormField>
      <ConnectionTest scope={scope} />
    </SpaceBetween>
  );
}

type Result = Awaited<ReturnType<typeof api.testLLMConnection>>;

/** Asks the saved service for one word. */
function ConnectionTest({ scope }: { scope: Scope }) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<Result | { failed: string } | null>(null);
  const test = async () => {
    setTesting(true);
    setResult(null);
    try {
      setResult(await api.testLLMConnection(scope));
    } catch (e) {
      setResult({ failed: e instanceof Error ? e.message : String(e) });
    } finally {
      setTesting(false);
    }
  };
  return (
    <SpaceBetween size="xs">
      <div className="inline-edit">
        <Button loading={testing} onClick={() => void test()}>Test connection</Button>
        <Box variant="small">Tests what is saved, so save your changes first.</Box>
      </div>
      <div aria-live="polite">
        {result && ("failed" in result ? (
          <Alert type="error" header="The test did not run">{result.failed}</Alert>
        ) : result.ok ? (
          <Alert type="success" header={`Connected in ${result.latency_ms} ms`}>
            {result.provider} / {result.model}{result.reply ? `. It replied "${result.reply}".` : ""}
          </Alert>
        ) : (
          <Alert type="error" header={`Could not reach ${result.provider} / ${result.model}`}>
            <span className="path">{result.error || "Unknown error"}</span>
          </Alert>
        ))}
      </div>
    </SpaceBetween>
  );
}
