"use client";

import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Input from "@cloudscape-design/components/input";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import SpaceBetween from "@cloudscape-design/components/space-between";
import {
  estimateCopilotCost, formatUsd, hasKnownRate, loadCustomRates, rateKey, saveCustomRate,
} from "@/lib/copilot-cost";
import { Status } from "@/components/common/status";
import { NumberField, type SettingsProps } from "./fields";

type Rate = { in: number; out: number };

/** How often the Co-Pilot looks at the call, and what that costs. */
export function CopilotCost({ settings, update }: SettingsProps) {
  const wide = settings.live_copilot_wide_interval_sec || 45;
  const hot = settings.live_copilot_hot_interval_sec || 0;
  // What will run: the Co-Pilot's own model, or else the main one.
  const provider = (settings.live_ai_provider || settings.ai_provider || "anthropic").trim();
  const model = (settings.live_claude_model || settings.claude_model || "").trim();
  const baseUrl = (settings.live_openai_base_url || settings.openai_base_url || "").trim();

  // A model newer than this version has no price here. It is asked for
  // once and kept on this computer.
  const [rates, setRates] = useState(loadCustomRates);
  const key = rateKey(provider, model);
  const own = rates[key];
  const setPrice = (rate: Rate) => {
    saveCustomRate(key, rate);
    setRates({ ...rates, [key]: rate });
  };
  const askPrice = provider === "anthropic" && !!model && !hasKnownRate(provider, model);
  const cost = estimateCopilotCost({
    wideIntervalSec: wide, hotIntervalSec: hot, provider, model, baseUrl, customRates: rates,
  });
  const name = model ? `${provider} / ${model}` : provider;

  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="The regular look reads the last four and a half minutes. The quick look reads the last 90 seconds and speaks up only when something can't wait."
        >
          How often the Co-Pilot looks
        </Header>
      )}
    >
      <SpaceBetween size="l">
        <ColumnLayout columns={2}>
          <NumberField
            label="Regular look (seconds)"
            constraint="From 15 to 300. Fewer is quicker, more is cheaper."
            min={15}
            max={300}
            step={5}
            value={wide}
            onChange={(v) => update({ live_copilot_wide_interval_sec: v })}
          />
          <NumberField
            label="Quick look (seconds)"
            constraint="From 0 to 60. 0 is off. Try 15."
            min={0}
            max={60}
            step={5}
            value={hot}
            onChange={(v) => update({ live_copilot_hot_interval_sec: v })}
          />
        </ColumnLayout>
        <SpaceBetween size="xs">
          {cost.currentHourlyUsd !== null ? (
            <Box>
              With {name}: <strong>about {formatUsd(cost.currentHourlyUsd)} per hour of recording</strong>
            </Box>
          ) : (
            <Status type="info">The price of {name} is not known here, so there is no estimate.</Status>
          )}
          <Box variant="small">
            {cost.widePerHour.toFixed(0)} regular
            {cost.hotPerHour > 0 ? ` and ${cost.hotPerHour.toFixed(0)} quick` : ""} looks an hour. The
            estimate can be 30% off.
          </Box>
          {cost.currentNote && <Status type="warning">{cost.currentNote}</Status>}
        </SpaceBetween>
        {askPrice && <PriceFields key={key} model={model} rate={own} onChange={setPrice} />}
        <ExpandableSection headerText="What other models would cost">
          <KeyValuePairs
            columns={2}
            items={cost.comparisons.map((c) => ({
              label: c.label, value: `${formatUsd(c.hourlyUsd)} an hour`,
            }))}
          />
        </ExpandableSection>
      </SpaceBetween>
    </Container>
  );
}

function PriceFields({ model, rate, onChange }: {
  model: string;
  rate?: Rate;
  onChange: (rate: Rate) => void;
}) {
  // As typed: "0." on the way to "0.8" is not a number yet.
  const [text, setText] = useState({ in: rate ? String(rate.in) : "", out: rate ? String(rate.out) : "" });
  const type = (side: "in" | "out", value: string) => {
    const next = { ...text, [side]: value };
    setText(next);
    const n = (v: string) => Math.max(0, parseFloat(v) || 0);
    onChange({ in: n(next.in), out: n(next.out) });
  };
  return (
    <FormField
      label={`Price of ${model}`}
      description="In US dollars for a million tokens, as its provider quotes it."
    >
      <div className="inline-edit">
        <Input
          type="number" step={0.01} placeholder="Input"
          ariaLabel="Input price per million tokens"
          value={text.in} onChange={({ detail }) => type("in", detail.value)}
        />
        <Input
          type="number" step={0.01} placeholder="Output"
          ariaLabel="Output price per million tokens"
          value={text.out} onChange={({ detail }) => type("out", detail.value)}
        />
      </div>
    </FormField>
  );
}
