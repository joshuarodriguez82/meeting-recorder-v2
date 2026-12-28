"use client";

import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type McpClientState, type McpStatus } from "@/lib/api";
import { MCP_CLIENTS, mcpClient, mcpConfigSnippet } from "@/lib/mcp-config";
import { toast } from "@/lib/notify";
import { Alerted } from "@/components/common/alerted";
import { CopyButton } from "@/components/common/copy-button";
import { Status } from "@/components/common/status";
import { useBackendAccess } from "./backend-access";
import { useLoaded } from "@/lib/use-loaded";
import { CopyField } from "./fields";

const why = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Lets AI assistants on this computer read the meetings. */
export function AiAccess() {
  const mcp = useLoaded(api.getMcpStatus);
  const { url, token } = useBackendAccess();
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Lets an AI assistant search your meetings, answer from your Knowledge Folders and list what you still owe. It can only read, only on this computer, and only while this app runs. It uses MCP, so any assistant that speaks it will do."
        >
          AI assistant access
        </Header>
      )}
    >
      <SpaceBetween size="l">
        {mcp.loading ? <Status type="loading">Checking</Status>
          : !mcp.data ? (
            <Status type="warning">
              The backend did not answer. Open Settings again once the app has started.
            </Status>
          ) : !mcp.data.bundled ? (
            <Alert type="info" header="This build does not carry the MCP server">
              That is usual when the app runs from its source. Set it up by hand from mcp-server/, as
              docs/ai-integrations.md describes.
            </Alert>
          ) : !mcp.data.installed ? <TurnOn onDone={mcp.set} />
            : (
              <SpaceBetween size="xxs">
                <Status type="success">Ready. Set up the tools you use below.</Status>
                <Box color="text-body-secondary">
                  {mcp.data.last_client_seen_at
                    ? `An AI assistant last used this at ${new Date(mcp.data.last_client_seen_at).toLocaleTimeString()}.`
                    : "No AI assistant has used this since the app started. That is right until you set one up and restart it."}
                </Box>
              </SpaceBetween>
            )}
        {mcp.data?.ready && <Tools python={mcp.data.python} launcher={mcp.data.launcher ?? ""} />}
        <ExpandableSection headerText="For tools that do not speak MCP">
          <SpaceBetween size="m">
            <CopyField
              label="API description"
              constraint="The app is a REST API with an OpenAPI description, for anything that can call HTTP."
              value={`${url}/openapi.json`}
            />
            <CopyField label="Access token" secret value={token} />
            <Alert type="warning">
              This token reads every transcript and document in your archive. Treat it like a password.
              The API answers on this computer only, so an assistant in the cloud can&apos;t reach it.
            </Alert>
          </SpaceBetween>
        </ExpandableSection>
      </SpaceBetween>
    </Container>
  );
}

function TurnOn({ onDone }: { onDone: (status: McpStatus) => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const turnOn = async () => {
    setBusy(true);
    setProblem("");
    try {
      const res = await api.installMcpSdk();
      if (res.ok) {
        toast.success("AI assistant access is on. Now set up your AI tool.");
        onDone(res.status);
        return;
      }
      // The installer's last lines say more than any words of ours.
      setProblem(res.output || "The installer failed and said nothing.");
    } catch (e) {
      setProblem(why(e));
    }
    setBusy(false);
  };
  return (
    <SpaceBetween size="s">
      <Alert
        type="info"
        header="Not turned on yet"
        action={<Button loading={busy} onClick={() => void turnOn()}>Turn on</Button>}
      >
        {busy ? "Downloading. This takes about a minute."
          : "One click adds the MCP library to the app. There is nothing else to install."}
      </Alert>
      {problem && (
        <Alerted header="It could not be turned on. The installer said:">
          <pre className="log">{problem}</pre>
        </Alerted>
      )}
    </SpaceBetween>
  );
}

const STATE: Record<string, (tool: string) => string> = {
  current: (t) => `${t} is set up`,
  stale: (t) => `${t} is set up, but points at files that have moved`,
  unreadable: (t) => `The settings of ${t} can't be read`,
  absent: (t) => `${t} is not set up yet`,
};

function Tools({ python, launcher }: { python: string; launcher: string }) {
  const [id, setId] = useState(MCP_CLIENTS[0].id);
  const clients = useLoaded(api.getMcpClients);
  const states = clients.data?.clients ?? [];
  const tool = mcpClient(id);
  const state = states.find((c) => c.client === id);
  const snippet = mcpConfigSnippet(id, python, launcher);
  return (
    <SpaceBetween size="m">
      <FormField
        label="Your AI tool"
        description="Each is set up on its own. Setting up one does nothing for the others."
      >
        <SegmentedControl
          label="Your AI tool"
          selectedId={id}
          onChange={({ detail }) => setId(detail.selectedId)}
          options={MCP_CLIENTS.map((c) => {
            const is = states.find((s) => s.client === c.id)?.state;
            return {
              id: c.id, text: c.label,
              iconName: is === "current" ? "status-positive" : is === "stale" ? "status-warning" : undefined,
            };
          })}
        />
      </FormField>
      {state?.writable
        ? <SetUp key={id} id={id} label={tool.label} state={state} onDone={() => void clients.again()} />
        : (
          <Box color="text-body-secondary">
            {tool.label} has to be set up by hand, with the text below: it keeps its settings where
            this app should not write.
          </Box>
        )}
      <FormField
        label={state?.writable ? "Or do it by hand"
          : tool.kind === "cli" ? "Run this once" : "Add this to its MCP settings"}
        constraintText={(
          <>
            {tool.where} The paths are those of this computer, so paste it as it is. There is no
            secret in it.
          </>
        )}
        secondaryControl={<CopyButton text={snippet} />}
        stretch
      >
        <pre className="log">{snippet}</pre>
      </FormField>
    </SpaceBetween>
  );
}

function SetUp({ id, label, state, onDone }: {
  id: string;
  label: string;
  state: McpClientState;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);
  const is = state.state;
  const setUp = async () => {
    setBusy(true);
    setSaid(null);
    try {
      const res = await api.setUpMcpClient(id);
      setSaid(res.ok
        ? { ok: true, text: `Written to ${res.path}. Quit ${label} completely and open it again.` }
        : { ok: false, text: res.error || "The settings could not be written." });
      if (res.ok) onDone();
    } catch (e) {
      setSaid({ ok: false, text: why(e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <SpaceBetween size="xs">
      <div className="inline-edit">
        <Status type={is === "current" ? "success" : is === "absent" ? "stopped" : "warning"}>
          {(STATE[is] ?? STATE.absent)(label)}
        </Status>
        <Button loading={busy} onClick={() => void setUp()}>
          {is === "current" ? "Write it again" : is === "stale" ? "Correct it" : `Set up ${label}`}
        </Button>
      </div>
      <Box color="text-body-secondary">
        <span className="path">{state.path}</span>. Your other servers and settings stay, and the
        file is backed up first.
      </Box>
      {is !== "absent" && (
        <Box>
          <strong>Then quit {label} completely.</strong> Closing its window is not enough: quit it
          from the menu bar or system tray. One that is still running keeps the old settings.
        </Box>
      )}
      <div aria-live="polite">
        {said && <Status type={said.ok ? "success" : "error"}>{said.text}</Status>}
      </div>
    </SpaceBetween>
  );
}
