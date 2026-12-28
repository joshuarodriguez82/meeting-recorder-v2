"use client";

import { useMemo, useState } from "react";
import Button from "@cloudscape-design/components/button";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { api, formatDuration, type SessionSummary } from "@/lib/api";
import { normalizeName } from "@/lib/client-admin";
import { clientRows, type ClientRow } from "@/lib/client-roster";
import type { OpenMeeting } from "@/lib/meeting-tabs";
import { navView } from "@/lib/nav";
import { toast } from "@/lib/notify";
import { shortDate } from "@/lib/short-date";
import { useFollowUps } from "@/lib/use-follow-ups";
import { Alerted } from "@/components/common/alerted";
import { DataTable } from "@/components/common/data-table";
import { ClientPage } from "@/components/clients/client-page";
import { NameDialog } from "@/components/clients/name-dialog";
import { useKeptFocus } from "@/lib/use-kept-focus";
import { useClientConfigs } from "@/components/clients/use-client-configs";

interface Props {
  sessions: SessionSummary[];
  onReload: () => void;
  onOpenSession: OpenMeeting;
}

type Row = ClientRow & { open: number | null };

/** Every client, and the page of the one that is opened. */
export function ClientsView({ sessions, onReload, onOpenSession }: Props) {
  const setUp = useClientConfigs();
  const { configs, failed } = setUp;
  const { items: followUps } = useFollowUps(sessions);
  // Made here, until the backend's list has them.
  const [made, setMade] = useState<string[]>([]);
  const [newProjects, setNewProjects] = useState<Record<string, string[]>>({});
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<{ client: string; tagging: boolean } | null>(null);

  const rows = useMemo((): Row[] => {
    const openOf = new Map<string, number>();
    for (const f of followUps ?? []) {
      const key = normalizeName(f.client);
      if (!f.done) openOf.set(key, (openOf.get(key) ?? 0) + 1);
    }
    const names = Object.values(configs ?? {}).map((c) => c.display_name ?? "");
    return clientRows(sessions, [...names, ...made]).map((r) => ({
      ...r, open: followUps && (openOf.get(normalizeName(r.name)) ?? 0),
    }));
  }, [sessions, configs, made, followUps]);

  const area = useKeptFocus<HTMLDivElement>(open?.client);
  const forget = (client: string) =>
    setMade((all) => all.filter((n) => normalizeName(n) !== normalizeName(client)));
  const known = (name: string) => rows.find((r) => normalizeName(r.name) === normalizeName(name))?.name;
  const create = async (typed: string) => {
    const there = known(typed);
    if (!there) {
      // Saved at once, so that it is there even if no meeting is chosen.
      await api.addClient(typed);
      setMade((all) => [...all, typed]);
      toast.success(`${typed} is ready`);
      void setUp.refresh();
    }
    setAdding(false);
    setOpen({ client: there ?? typed, tagging: true });
  };

  if (open) {
    const { client } = open;
    const key = normalizeName(client);
    return (
      <div ref={area} tabIndex={-1} className="no-outline">
        <ClientPage
          key={key}
          client={client}
          clients={rows.map((r) => r.name)}
          config={setUp.of(client)}
          sessions={sessions}
          followUps={followUps}
          newProjects={newProjects[key] ?? []}
          startTagging={open.tagging}
          onNewProject={(name) => setNewProjects((all) => ({ ...all, [key]: [...(all[key] ?? []), name] }))}
          onConfig={(changes) => setUp.change(client, changes)}
          onOpenSession={onOpenSession}
          onReload={onReload}
          onBack={() => setOpen(null)}
          onRenamed={(name) => {
            forget(client);
            setOpen({ client: name, tagging: false });
            void setUp.refresh();
            // Its meetings carry the name, so they changed too.
            onReload();
          }}
          onDeleted={() => {
            forget(client);
            setOpen(null);
            void setUp.refresh();
            onReload();
          }}
        />
      </div>
    );
  }

  return (
    <div ref={area} tabIndex={-1} className="no-outline">
      <SpaceBetween size="m">
        {failed && (
          <Alerted
            type="warning"
            header={rows.length ? "Some clients may be missing from this list" : "Your clients could not be read"}
          >
            <SpaceBetween size="xs">
              <div>
                {rows.length
                  ? "Those without meetings could not be read just now."
                  : "Reading them went wrong just now."}
                {" "}Nothing was deleted. The app keeps trying.
              </div>
              <Button onClick={() => void setUp.refresh()}>Try now</Button>
            </SpaceBetween>
          </Alerted>
        )}
        {!(failed && !rows.length) && (
          <DataTable<Row>
            id="clients"
            title="Clients"
            description={navView("clients")?.description}
            noun={["client", "clients"]}
            items={rows}
            rowId={(r) => normalizeName(r.name)}
            loading={!configs && !failed && !rows.length}
            empty="No clients yet. Create one to keep the meetings of a customer together."
            searchText={(r) => r.name}
            searchPlaceholder="Find a client"
            defaultSort={{ columnId: "name" }}
            actions={<Button variant="primary" onClick={() => setAdding(true)}>New client</Button>}
            columns={[
              {
                id: "name",
                header: "Client",
                isRowHeader: true,
                sortingField: "name",
                minWidth: 200,
                cell: (r) => (
                  <Link
                    href="#"
                    onFollow={(e) => { e.preventDefault(); setOpen({ client: r.name, tagging: false }); }}
                  >
                    {r.name}
                  </Link>
                ),
              },
              { id: "meetings", header: "Meetings", sortingField: "meetings", cell: (r) => r.meetings },
              { id: "projects", header: "Projects", sortingField: "projects", cell: (r) => r.projects },
              { id: "open", header: "Open actions", minWidth: 135, rank: 1, sortingField: "open", cell: (r) => r.open ?? "-" },
              {
                id: "seconds",
                header: "Recorded",
                sortingField: "seconds",
                brief: (r) => r.seconds > 0 && `${formatDuration(r.seconds)} recorded`,
                cell: (r) => (r.seconds ? formatDuration(r.seconds) : "-"),
              },
              {
                id: "latest",
                header: "Last meeting",
                sortingField: "latest",
                minWidth: 165,
                rank: 1,
                brief: (r) => r.latest && `last ${shortDate(r.latest)}`,
                cell: (r) => shortDate(r.latest),
              },
            ]}
          />
        )}
        {adding && (
          <NameDialog
            title="New client"
            label="Client name"
            placeholder="e.g. Initech"
            button={(name) => (known(name) ? "Open" : "Create")}
            note={(name) => (known(name)
              ? `${known(name)} already exists. It opens, to choose meetings for it.`
              : "Next, choose its meetings.")}
            onDone={create}
            onClose={() => setAdding(false)}
          />
        )}
      </SpaceBetween>
    </div>
  );
}
