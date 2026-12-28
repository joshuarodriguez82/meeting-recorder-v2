"use client";

import { useEffect, useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, type EngagementRegister, type SessionSummary } from "@/lib/api";
import { clientsOf, projectsOf } from "@/lib/engagement";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { Alerted } from "@/components/common/alerted";
import { Status } from "@/components/common/status";
import { EngagementDetails } from "@/components/engagements/details";
import { RegisterTables } from "@/components/engagements/register-tables";

const ALL_PROJECTS = { value: "", label: "All projects" };
const why = (e: unknown) => (e instanceof Error ? e.message : String(e));
const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : "-");

/** Everything said about one client's work, over all of its meetings. */
export function EngagementView({ sessions, onOpenSession }: {
  sessions: SessionSummary[];
  onOpenSession: OpenMeeting;
}) {
  const clients = useMemo(() => clientsOf(sessions), [sessions]);
  // A new object asks again, for the same client too.
  const [asked, setAsked] = useState<{ client: string; project: string } | null>(null);
  const [got, setGot] = useState<{ of: object; register?: EngagementRegister; error?: string } | null>(null);
  const [exporting, setExporting] = useState(false);
  const projects = useMemo(
    () => (asked ? projectsOf(sessions, asked.client) : []), [sessions, asked]);

  useEffect(() => {
    if (!asked) return;
    let gone = false;
    api.engagementRegister(asked.client, asked.project)
      .then((r) => { if (!gone) setGot({ of: asked, register: r.register }); })
      .catch((e) => { if (!gone) setGot({ of: asked, error: why(e) }); });
    return () => { gone = true; };
  }, [asked]);
  const loading = !!asked && got?.of !== asked;
  const register = loading ? undefined : got?.register;

  const toExcel = async () => {
    if (!asked) return;
    setExporting(true);
    try {
      const r = await api.engagementExport(asked.client, asked.project);
      if (r.warning) toast.warning(r.warning, { description: r.path });
      else toast.success("The workbook is written", { description: r.path });
    } catch (e) {
      toast.error("The workbook was not written", { description: why(e) });
    } finally {
      setExporting(false);
    }
  };

  return (
    <ContentLayout
      header={(
        <SpaceBetween size="m">
          <Header
            variant="h1"
            description={navView("engagements")?.description}
            actions={(
              <SpaceBetween direction="horizontal" size="xs">
                <Button
                  iconName="refresh"
                  ariaLabel="Refresh"
                  disabled={!asked}
                  loading={loading}
                  onClick={() => setAsked(asked && { ...asked })}
                />
                <Button disabled={!register} loading={exporting} onClick={() => void toExcel()}>
                  Export to Excel
                </Button>
              </SpaceBetween>
            )}
          >
            Engagements
          </Header>
          <SpaceBetween direction="horizontal" size="xs">
            <Select
              ariaLabel="Client"
              placeholder="Pick a client"
              selectedOption={asked && { value: asked.client, label: asked.client }}
              onChange={({ detail }) =>
                setAsked({ client: detail.selectedOption.value ?? "", project: "" })}
              options={clients.map((c) => ({ value: c, label: c }))}
              filteringType={clients.length > 10 ? "auto" : "none"}
              empty="No meeting has a client yet"
            />
            <Select
              ariaLabel="Project"
              disabled={!projects.length}
              selectedOption={asked?.project ? { value: asked.project, label: asked.project } : ALL_PROJECTS}
              onChange={({ detail }) =>
                setAsked(asked && { ...asked, project: detail.selectedOption.value ?? "" })}
              options={[ALL_PROJECTS, ...projects.map((p) => ({ value: p, label: p }))]}
            />
          </SpaceBetween>
        </SpaceBetween>
      )}
    >
      {!asked && (
        <Container>
          <Box color="text-body-secondary">
            Pick a client to see every requirement, decision, action item and
            open question from all of its meetings.
          </Box>
        </Container>
      )}
      {loading && <Container><Status type="loading">Reading the meetings</Status></Container>}
      {!loading && got?.error && (
        <Alerted header="The register could not be built">{got.error}</Alerted>
      )}
      {register && (
        <SpaceBetween size="l">
          <Container header={<Header variant="h2">Meetings</Header>}>
            <KeyValuePairs
              columns={4}
              items={[
                { label: "Recorded", value: String(register.session_count) },
                { label: "First", value: day(register.first_meeting_at) },
                { label: "Last", value: day(register.last_meeting_at) },
                {
                  label: "Commitments still open",
                  value: register.counts.total_commitments
                    ? `${register.counts.outstanding_commitments} of ${register.counts.total_commitments}`
                    : "-",
                },
              ]}
            />
          </Container>
          <EngagementDetails
            client={register.client}
            project={register.project}
            details={register.overlay}
            onSaved={(overlay) => setGot((g) => (
              g?.of === asked && g.register ? { ...g, register: { ...g.register, overlay } } : g))}
          />
          <RegisterTables
            key={`${register.client}|${register.project}`}
            register={register}
            onOpenSession={onOpenSession}
          />
        </SpaceBetween>
      )}
    </ContentLayout>
  );
}
