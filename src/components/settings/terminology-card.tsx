"use client";

import { useState } from "react";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import { api, type Terminology } from "@/lib/api";
import { confirmDialog } from "@/lib/confirm";
import { toast } from "@/lib/notify";
import { correctionsText, readTerminology, termsText } from "@/lib/terminology";
import { Status } from "@/components/common/status";
import { useLoaded } from "./fields";

/** Names and shorthand the transcriber would otherwise get wrong. */
export function TerminologyCard() {
  const { data, error, set } = useLoaded(api.getTerminology);
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Helps the transcript spell the names and shorthand of your trade. Applies to the next recording you process."
        >
          Domain terminology
        </Header>
      )}
    >
      {error ? (
        <Status type="error">
          It could not be loaded: {error instanceof Error ? error.message : String(error)}
        </Status>
      ) : !data ? <Status type="loading">Loading</Status> : (
        // Filled in anew when what is saved comes back.
        <Editor key={JSON.stringify(data)} saved={data} onSaved={set} />
      )}
    </Container>
  );
}

function Editor({ saved, onSaved }: { saved: Terminology; onSaved: (t: Terminology) => void }) {
  const [terms, setTerms] = useState(() => termsText(saved));
  const [corrections, setCorrections] = useState(() => correctionsText(saved));
  const [busy, setBusy] = useState<"save" | "reset" | null>(null);

  const save = async () => {
    setBusy("save");
    try {
      const now = await api.putTerminology(readTerminology(terms, corrections));
      toast.success("Terminology saved");
      setTerms(termsText(now));
      setCorrections(correctionsText(now));
      onSaved(now);
    } catch (e) {
      toast.error(`Terminology not saved: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(null);
    }
  };
  const reset = async () => {
    if (!(await confirmDialog(
      "Your terms and corrections are replaced by the list that came with the app. This can't be undone.",
      { title: "Reset terminology to defaults?" },
    ))) return;
    setBusy("reset");
    try {
      onSaved(await api.resetTerminology());
      toast.success("Terminology reset to defaults");
    } catch (e) {
      toast.error(`Terminology not reset: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <SpaceBetween size="l">
      <FormField label="Terms" description="One to a line, spelled as you want them." stretch>
        <Textarea
          value={terms}
          onChange={({ detail }) => setTerms(detail.value)}
          rows={8}
          spellcheck={false}
          placeholder={"Amazon Connect\nGenesys Cloud\nCCaaS"}
        />
      </FormField>
      <FormField
        label="Corrections"
        description="One to a line: what the transcript says = what it should say. Capitals on the left make no difference."
        stretch
      >
        <Textarea
          value={corrections}
          onChange={({ detail }) => setCorrections(detail.value)}
          rows={7}
          spellcheck={false}
          placeholder={"genesis = Genesys\nyou see ex = UCCX"}
        />
      </FormField>
      <SpaceBetween direction="horizontal" size="xs">
        <Button loading={busy === "save"} disabled={!!busy} onClick={() => void save()}>
          Save terminology
        </Button>
        <Button loading={busy === "reset"} disabled={!!busy} onClick={() => void reset()}>
          Reset to defaults
        </Button>
      </SpaceBetween>
    </SpaceBetween>
  );
}
