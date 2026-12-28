"use client";

import { useEffect, useState } from "react";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import FormField from "@cloudscape-design/components/form-field";
import Input from "@cloudscape-design/components/input";
import Select from "@cloudscape-design/components/select";
import { api } from "@/lib/api";
import { Suggest } from "@/components/common/suggest";
import type { RecordForm } from "./use-record-form";

/** What the meeting is. Before a recording and during one. */
export function DetailsFields({ form, clients, projectsByClient }: {
  form: RecordForm;
  clients: string[];
  projectsByClient: Record<string, string[]>;
}) {
  const [templates, setTemplates] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    api.getTemplates()
      .then((all) => { if (live) setTemplates(all.map((t) => t.name)); })
      .catch(() => { /* the one in use is still offered */ });
    return () => { live = false; };
  }, []);

  const { details, set } = form;
  const client = details.client.trim().toLowerCase();
  const projects = client ? projectsByClient[client] ?? []
    : [...new Set(Object.values(projectsByClient).flat())].sort();
  return (
    <ColumnLayout columns={2}>
      <FormField label="Meeting name">
        <Input
          value={details.display_name}
          onChange={({ detail }) => set({ display_name: detail.value })}
          placeholder="Acme design review"
          autoComplete={false}
        />
      </FormField>
      <FormField label="Template">
        <Select
          selectedOption={{ value: details.template, label: details.template }}
          options={[...new Set([details.template, ...templates])].map((t) => ({ value: t, label: t }))}
          onChange={({ detail }) => set({ template: detail.selectedOption.value ?? "General" })}
        />
      </FormField>
      <Suggest
        label="Client"
        value={details.client}
        onChange={(client) => set({ client })}
        options={clients}
      />
      <Suggest
        label="Project"
        value={details.project}
        onChange={(project) => set({ project })}
        options={projects}
      />
    </ColumnLayout>
  );
}
