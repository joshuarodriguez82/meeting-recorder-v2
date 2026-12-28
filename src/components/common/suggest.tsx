"use client";

import Autosuggest from "@cloudscape-design/components/autosuggest";
import FormField from "@cloudscape-design/components/form-field";
import type { ReactNode } from "react";

/** A field that takes anything, and offers what was used before. */
export function Suggest({
  label, value, onChange, options, description, placeholder = "Type a new one or pick one",
  disabled = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: string[];
  description?: ReactNode;
  placeholder?: string;
  disabled?: boolean;
}) {
  return (
    <FormField label={label} description={description}>
      <Autosuggest
        value={value}
        onChange={({ detail }) => onChange(detail.value)}
        options={options.map((o) => ({ value: o }))}
        enteredTextLabel={(v) => `Use "${v}"`}
        placeholder={placeholder}
        empty="None yet"
        disabled={disabled}
        disableBrowserAutocorrect
      />
    </FormField>
  );
}
