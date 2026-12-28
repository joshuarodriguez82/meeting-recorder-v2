"use client";

import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { Diagnostics } from "./diagnostics";
import { DiagnosticsExport } from "./diagnostics-export";
import { NumberField, SwitchField, type SettingsProps } from "./fields";
import { KnownSpeakers } from "./known-speakers";
import { SearchIndex } from "./search-index";
import { Storage } from "./storage";
import { TerminologyCard } from "./terminology-card";

/** What the app keeps and knows, and how it is doing. */
export function DataTab({ settings, update }: SettingsProps) {
  return (
    <SpaceBetween size="l">
      <Diagnostics />
      <DiagnosticsExport />
      <TerminologyCard />
      <KnownSpeakers />
      <SearchIndex />
      <Container header={<Header variant="h2">Knowledge Folders</Header>}>
        <SpaceBetween size="l">
          <SwitchField
            label="Keep client Knowledge Folders indexed"
            description="Finds the documents you add later, one client at a time and never while you record or process. It is done on this computer and costs nothing."
            checked={settings.auto_index_knowledge}
            onChange={(auto_index_knowledge) => update({ auto_index_knowledge })}
          />
          <NumberField
            label="Check every (minutes)"
            constraint="From 5 to 1440. Checking a cloud folder uses the network each time."
            min={5}
            max={1440}
            disabled={!settings.auto_index_knowledge}
            value={settings.auto_index_interval_minutes}
            onChange={(v) => update({ auto_index_interval_minutes: v })}
          />
        </SpaceBetween>
      </Container>
      <Storage settings={settings} update={update} />
    </SpaceBetween>
  );
}
