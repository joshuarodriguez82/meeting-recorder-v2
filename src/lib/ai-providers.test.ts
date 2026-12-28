import { describe, expect, it } from "vitest";
import {
  needsAddress, openRouterModels, provider, PROVIDERS, providerOf, switchTo,
} from "./ai-providers";

const claude = { provider: "anthropic", baseUrl: "", model: "claude-haiku-5-5" };

describe("ai providers", () => {
  it("knows each service again by what is saved for it", () => {
    for (const { id } of PROVIDERS) expect(providerOf(switchTo(id, claude))).toBe(id);
  });

  it("fills in the address and a model", () => {
    expect(switchTo("ollama", claude)).toEqual({
      provider: "openai", baseUrl: "http://localhost:11434/v1", model: "llama3.1",
    });
    expect(switchTo("anthropic", switchTo("groq", claude))).toEqual(claude);
  });

  it("keeps a model the service has", () => {
    const other = provider("ollama").models[2].value;
    expect(switchTo("ollama", { ...claude, model: other }).model).toBe(other);
  });

  it("can go from any service to one of your own", () => {
    for (const { id } of PROVIDERS) {
      expect(providerOf(switchTo("custom", switchTo(id, claude)))).toBe("custom");
    }
    const own = { provider: "openai", baseUrl: "https://ai.example.com/v1", model: "m" };
    expect(switchTo("custom", own)).toEqual(own);
  });

  it("says when a service has no address yet", () => {
    expect(PROVIDERS.filter((p) => needsAddress(switchTo(p.id, claude))).map((p) => p.id)).toEqual(["custom"]);
    expect(needsAddress({ provider: "openai", baseUrl: "https://ai.example.com/v1" })).toBe(false);
  });

  it("uses OpenRouter's free models of today, and keeps the paid ones", () => {
    const today = openRouterModels([{ value: "zorg/one:free", label: "One" }]);
    expect(today[0].value).toBe("zorg/one:free");
    expect(today.slice(1).every((m) => !m.value.endsWith(":free"))).toBe(true);
    expect(today.length).toBeGreaterThan(1);
    expect(openRouterModels([])).toBe(provider("openrouter").models);
  });
});
