/**
 * The AI services Settings offers, for summaries and for the Co-Pilot.
 *
 * The backend knows two kinds: "anthropic", and "openai" for anything
 * that speaks that protocol at some address. Which of the services an
 * address belongs to is worked out here.
 */

export interface Model { value: string; label: string }

export type ProviderId =
  "anthropic" | "groq" | "gemini" | "openrouter" | "ollama" | "custom";

/** What the backend keeps for one use of a model. */
export interface AiChoice {
  /** "" for the Co-Pilot when it uses the main one. */
  provider: string;
  baseUrl: string;
  model: string;
}

// Used until the provider's own list is here, and when it can't be had.
const ANTHROPIC_MODELS: Model[] = [
  { value: "claude-haiku-5-5", label: "Claude Haiku 5.5 · cheapest, great for summaries" },
  { value: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 · premium (~20× Haiku 5.5)" },
  { value: "claude-opus-5-5", label: "Claude Opus 5.5 · max quality (~40× Haiku 5.5)" },
  { value: "claude-haiku-4-5", label: "Claude Haiku 4.5 · previous Haiku (10× Haiku 5.5)" },
  { value: "claude-sonnet-4-6", label: "Claude Sonnet 4.6 · previous Sonnet" },
  // Pinned dated id, NOT the "-latest" alias: the API returns 404
  // not_found for claude-3-5-haiku-latest, so the alias is unusable here.
  { value: "claude-3-5-haiku-20241022", label: "Claude Haiku 3.5 · legacy" },
];

// The ":free" ending is needed: without it OpenRouter bills the request.
const OPENROUTER_MODELS: Model[] = [
  { value: "meta-llama/llama-3.3-70b-instruct:free", label: "Llama 3.3 70B (free)" },
  { value: "google/gemini-2.0-flash-exp:free", label: "Gemini 2.0 Flash (free)" },
  { value: "qwen/qwen-2.5-72b-instruct:free", label: "Qwen 2.5 72B (free)" },
  { value: "deepseek/deepseek-r1:free", label: "DeepSeek R1 (free, reasoning)" },
  { value: "mistralai/mistral-small-3.1-24b-instruct:free", label: "Mistral Small 3.1 (free)" },
  { value: "anthropic/claude-haiku-4-5", label: "Claude Haiku 4.5 (paid pass-through)" },
  { value: "openai/gpt-4o-mini", label: "GPT-4o mini (paid pass-through)" },
];

// Each has to be pulled first: `ollama pull <name>`.
const OLLAMA_MODELS: Model[] = [
  { value: "llama3.1", label: "Llama 3.1 8B (default)" },
  { value: "llama3.3", label: "Llama 3.3 70B" },
  { value: "qwen2.5", label: "Qwen 2.5 7B" },
  { value: "mistral", label: "Mistral 7B" },
  { value: "phi3", label: "Phi-3 3.8B · small + fast" },
];

const GROQ_MODELS: Model[] = [
  { value: "llama-3.3-70b-versatile", label: "Llama 3.3 70B Versatile (free, fast)" },
  { value: "llama-3.1-8b-instant", label: "Llama 3.1 8B Instant (free, fastest)" },
  { value: "mixtral-8x7b-32768", label: "Mixtral 8x7B (free)" },
  { value: "gemma2-9b-it", label: "Gemma 2 9B (free)" },
];

const GEMINI_MODELS: Model[] = [
  { value: "gemini-2.5-flash", label: "Gemini 2.5 Flash (recommended)" },
  { value: "gemini-2.5-flash-lite", label: "Gemini 2.5 Flash-Lite (faster, cheaper)" },
  { value: "gemini-2.5-pro", label: "Gemini 2.5 Pro (highest quality, slower)" },
  { value: "gemini-2.0-flash", label: "Gemini 2.0 Flash (legacy)" },
  { value: "gemini-2.0-flash-lite", label: "Gemini 2.0 Flash-Lite (legacy)" },
  { value: "gemini-1.5-flash", label: "Gemini 1.5 Flash (legacy)" },
];

export interface Provider {
  id: ProviderId;
  label: string;
  /** Its address, "" when there is none to fill in. */
  base: string;
  models: Model[];
  /** What its key is called and looks like. None for one without keys. */
  key?: { label: string; looksLike: string; from?: string };
}

export const PROVIDERS: Provider[] = [
  {
    id: "anthropic", label: "Anthropic (Claude)", base: "", models: ANTHROPIC_MODELS,
    key: {
      label: "Anthropic API key", looksLike: "sk-ant-api03-...",
      from: "https://console.anthropic.com/settings/keys",
    },
  },
  {
    id: "groq", label: "Groq: free and fast (Llama, Mixtral, Gemma)",
    base: "https://api.groq.com/openai/v1", models: GROQ_MODELS,
    key: { label: "Groq API key", looksLike: "gsk_...", from: "https://console.groq.com/keys" },
  },
  {
    id: "gemini", label: "Google Gemini: free tier",
    base: "https://generativelanguage.googleapis.com/v1beta/openai", models: GEMINI_MODELS,
    key: { label: "Gemini API key", looksLike: "AIza...", from: "https://aistudio.google.com/apikey" },
  },
  {
    id: "openrouter", label: "OpenRouter: free Llama, Gemini, Qwen and DeepSeek",
    base: "https://openrouter.ai/api/v1", models: OPENROUTER_MODELS,
    key: { label: "OpenRouter API key", looksLike: "sk-or-v1-...", from: "https://openrouter.ai/settings/keys" },
  },
  {
    id: "ollama", label: "Ollama: free, on this computer",
    base: "http://localhost:11434/v1", models: OLLAMA_MODELS,
  },
  {
    id: "custom", label: "Another service that speaks the OpenAI protocol", base: "", models: [],
    key: { label: "API key", looksLike: "The key that service gave you" },
  },
];

export const provider = (id: ProviderId): Provider => PROVIDERS.find((p) => p.id === id)!;

/** Which service this is. */
export function providerOf({ provider: kind, baseUrl }: Pick<AiChoice, "provider" | "baseUrl">): ProviderId {
  if (kind !== "openai") return "anthropic";
  const base = baseUrl.toLowerCase();
  if (base.includes("openrouter")) return "openrouter";
  if (base.includes("groq.com")) return "groq";
  if (base.includes("generativelanguage.googleapis")) return "gemini";
  if (base.includes("localhost") || base.includes("127.0.0.1")) return "ollama";
  return "custom";
}

/** Whether the service still has to be told where it is. Without an
 *  address the backend takes OpenRouter, and meetings would go there. */
export function needsAddress(choice: Pick<AiChoice, "provider" | "baseUrl">): boolean {
  return providerOf(choice) === "custom" && !choice.baseUrl.trim();
}

/** The choice after picking another service: its address, and one of its
 *  models unless the one there is one already. Keys are left alone, so
 *  going back needs no typing. */
export function switchTo(id: ProviderId, now: AiChoice): AiChoice {
  const { base, models } = provider(id);
  if (id === "custom") {
    // Another service's address would make it that service again.
    return { ...now, provider: "openai", baseUrl: providerOf(now) === "custom" ? now.baseUrl : "" };
  }
  return {
    provider: id === "anthropic" ? "anthropic" : "openai",
    baseUrl: base,
    model: models.some((m) => m.value === now.model) ? now.model : models[0].value,
  };
}

/** OpenRouter's free models change all the time and come from its list.
 *  Those that are paid for do not. */
export function openRouterModels(free: Model[]): Model[] {
  return free.length
    ? [...free, ...OPENROUTER_MODELS.filter((m) => !m.value.endsWith(":free"))]
    : OPENROUTER_MODELS;
}
