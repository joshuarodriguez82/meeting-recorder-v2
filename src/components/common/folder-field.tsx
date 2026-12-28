"use client";

import type { ReactNode } from "react";
import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import { toast } from "@/lib/notify";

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
