"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Link from "@cloudscape-design/components/link";
import Select from "@cloudscape-design/components/select";
import Toggle from "@cloudscape-design/components/toggle";
import type { Settings } from "@/lib/api";
import { settledNumber, typedNumber } from "@/lib/number-field";
import { toast } from "@/lib/notify";
import { CopyButton } from "@/components/common/copy-button";

/** What each tab gets: the settings as they are on screen. */
export interface SettingsProps {
  settings: Settings;
  update: (changes: Partial<Settings>) => void;
}

export function SwitchField({ label, description, checked, onChange }: {
  label: string;
  description?: ReactNode;
  checked: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <Toggle
      checked={checked}
      onChange={({ detail }) => onChange(detail.checked)}
      description={description}
    >
      {label}
    </Toggle>
  );
}

/** A whole number. It can be typed in any order; the limits apply once
 *  the field is left. */
export function NumberField({
  label, description, constraint, value, onChange, min, max, step = 1, disabled = false,
}: {
  label: string;
  description?: ReactNode;
  constraint?: ReactNode;
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step?: number;
  disabled?: boolean;
}) {
  // What is typed, and the number from before: on the way to an empty box
  // "30" is a "3" for a moment, and that is not what to go back to.
  const [draft, setDraft] = useState<{ text: string; before: number } | null>(null);
  return (
    <FormField label={label} description={description} constraintText={constraint}>
      <div className="number-box">
        <Input
          type="number"
          inputMode="numeric"
          step={step}
          disabled={disabled}
          value={draft?.text ?? String(value)}
          onChange={({ detail }) => {
            setDraft({ text: detail.value, before: draft?.before ?? value });
            const n = typedNumber(detail.value, { min, max });
            if (n !== null) onChange(n);
          }}
          onBlur={() => {
            if (draft === null) return;
            const n = settledNumber(draft.text, draft.before, { min, max });
            setDraft(null);
            if (n !== value) onChange(n);
          }}
        />
      </div>
    </FormField>
  );
}

export function SelectField({ label, description, value, onChange, options }: {
  label: string;
  description?: ReactNode;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
}) {
  return (
    <FormField label={label} constraintText={description}>
      <Select
        // One that is not on the list still shows as what it is.
        selectedOption={options.find((o) => o.value === value) ?? { value, label: value }}
        options={options}
        onChange={({ detail }) => onChange(detail.selectedOption.value ?? "")}
        expandToViewport
      />
    </FormField>
  );
}

export function TextField({
  label, description, constraint, error, value, onChange, placeholder, secret = false,
}: {
  label: string;
  description?: ReactNode;
  constraint?: ReactNode;
  error?: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  secret?: boolean;
}) {
  return (
    <FormField label={label} description={description} constraintText={constraint} errorText={error}>
      <Input
        type={secret ? "password" : "text"}
        value={value}
        onChange={({ detail }) => onChange(detail.value)}
        placeholder={placeholder}
        autoComplete={false}
        disableBrowserAutocorrect
        spellcheck={false}
      />
    </FormField>
  );
}

export function FolderField({ label, description, constraint, value, onChange, placeholder }: {
  label: string;
  description?: ReactNode;
  constraint?: ReactNode;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}) {
  const browse = async () => {
    try {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const picked = await open({
        directory: true, multiple: false, defaultPath: value || undefined, title: label,
      });
      if (typeof picked === "string" && picked) onChange(picked);
    } catch (e) {
      toast.error(`The folder picker did not open: ${e instanceof Error ? e.message : e}`);
    }
  };
  return (
    <FormField
      label={label}
      description={description}
      constraintText={constraint}
      secondaryControl={<Button ariaLabel={`Browse: ${label}`} onClick={() => void browse()}>Browse</Button>}
    >
      <Input
        value={value}
        onChange={({ detail }) => onChange(detail.value)}
        placeholder={placeholder}
        autoComplete={false}
        spellcheck={false}
      />
    </FormField>
  );
}

/** Something to take elsewhere, such as an address or a token. */
export function CopyField({ label, constraint, value, secret = false, actions }: {
  label: string;
  constraint?: ReactNode;
  value: string;
  secret?: boolean;
  actions?: ReactNode;
}) {
  const [shown, setShown] = useState(!secret);
  return (
    <FormField
      label={label}
      constraintText={constraint}
      secondaryControl={(
        <div className="row-actions">
          {secret && (
            <Button onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"}</Button>
          )}
          <CopyButton text={value} />
          {actions}
        </div>
      )}
    >
      <Input type={shown ? "text" : "password"} value={value} readOnly />
    </FormField>
  );
}

export function Out({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} external externalIconAriaLabel="Opens in your browser" fontSize="inherit">
      {children}
    </Link>
  );
}

/** Loads something once, when the card is first shown. `again` asks for
 *  it anew. A reply that comes after the card is gone is dropped. */
export function useLoaded<T>(load: () => Promise<T>) {
  const [state, setState] = useState<{ data: T | null; error: unknown; loading: boolean }>(
    { data: null, error: null, loading: true });
  const how = useRef(load);
  const gone = useRef(false);
  const ask = useRef(async () => {
    try {
      const data = await how.current();
      if (!gone.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (!gone.current) setState((s) => ({ ...s, error, loading: false }));
    }
  });
  useEffect(() => { how.current = load; });
  useEffect(() => {
    gone.current = false;
    void ask.current();
    return () => { gone.current = true; };
  }, []);
  return {
    ...state,
    set: (data: T) => setState({ data, error: null, loading: false }),
    again: () => {
      setState((s) => ({ ...s, loading: true }));
      return ask.current();
    },
  };
}
