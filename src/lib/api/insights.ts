import { request } from "./client";

// --- Daily Briefing types ---
export interface BriefingTopPriority {
  title: string;
  detail: string;
  why: string;
}

export interface BriefingAction {
  id: string;
  title: string;
  detail: string;
  who: string;
  due: string;
  source: string;
  done_at: string | null;
}

export interface BriefingAgendaItem {
  id: string;
  title: string;
  time: string;
  /** "" where the invite had no exact time. */
  end_iso?: string;
  duration: string;
  role: string; // host | attendee | optional | ""
  meeting_type: string; // discovery | sow | status | technical | demo | internal | general | ""
  client: string;
  attendees: string[];
  notes: string;
  status: "scheduled" | "cancelled" | "now" | "done";
}

export interface BriefingFyi {
  id: string;
  title: string;
  detail: string;
  category: string; // market | client | internal | personal | ""
}

export interface DailyBriefing {
  date: string;
  imported_at: string;
  source: string;
  greeting: string;
  top_priority: BriefingTopPriority | null;
  needs_response: BriefingAction[];
  agenda: BriefingAgendaItem[];
  schedule_notes: string[];
  fyi: BriefingFyi[];
  raw_text: string;
}

export interface InsightsRow {
  label: string;
  seconds: number;
}

export interface InsightsTopic {
  phrase: string;
  count: number;
}

export interface StaleCommitment {
  commitment_id: string;
  session_id: string;
  owner: string;
  side: string;
  description: string;
  due_date_iso: string;
  is_overdue: boolean;
  session_display_name: string;
  session_client: string;
  session_started_at: string;
}

export interface OpenDecision {
  session_id: string;
  session_display_name: string;
  session_client: string;
  session_started_at: string;
  title: string;
  decided: string;
  item_hash: string;
}

export interface OpenActionItem {
  session_id: string;
  session_display_name: string;
  session_client: string;
  session_started_at: string;
  owner: string;
  description: string;
  due: string;
  item_hash: string;
}

// A confirmed owner-name merge (e.g. "Samantha" -> "Sam"). `members` are
// tier-2 normalised keys (see src/lib/owner-grouping.ts). Backend:
// services/owner_service.py's OwnerAliasStore.
export interface OwnerAlias {
  id: string;
  canonical: string;
  members: string[];
}

export interface OwnerSuggestionMember {
  key: string;
  display: string;
  count: number;
}

// A judgement-call merge candidate the user must accept before it
// takes effect — see owner_service.py's suggest_groups().
export interface OwnerSuggestionGroup {
  group_id: string;
  suggested_canonical: string;
  members: OwnerSuggestionMember[];
}

export interface InsightsSummary {
  window: {
    since: string | null;
    until: string | null;
    client: string | null;
    session_count: number;
    total_seconds: number;
  };
  time_allocation: {
    by_client: InsightsRow[];
    by_template: InsightsRow[];
    by_project: InsightsRow[];
  };
  topics: Record<string, InsightsTopic[]>;
  open_loops: {
    stale_commitments: StaleCommitment[];
    un_implemented_decisions: OpenDecision[];
    unchecked_action_items: OpenActionItem[];
    counts: {
      stale_commitments: number;
      un_implemented_decisions: number;
      unchecked_action_items: number;
    };
  };
}

export const insightsApi = {
  // Cross-meeting analytics for the Insights view. Computed
  // server-side from session JSONs + commitments/item-status
  // sidecars. The result is small (a few KB at most), so we don't
  // bother with caching on the client.
  getInsights: (params: { since?: string; until?: string; client?: string } = {}) => {
    const q = new URLSearchParams();
    if (params.since) q.set("since", params.since);
    if (params.until) q.set("until", params.until);
    if (params.client) q.set("client", params.client);
    const qs = q.toString();
    return request<InsightsSummary>(
      `/insights/summary${qs ? `?${qs}` : ""}`);
  },
  // Owner grouping (Follow Ups + Commitments owner normalisation) —
  // see src/lib/owner-grouping.ts for the split/normalise rules these
  // aliases layer on top of, and backend/services/owner_service.py for
  // the source of truth both mirror.
  getOwnerAliases: () =>
    request<{ aliases: OwnerAlias[] }>("/owners/aliases"),
  createOwnerAlias: (canonical: string, members: string[]) =>
    request<OwnerAlias>("/owners/aliases", {
      method: "POST",
      body: JSON.stringify({ canonical, members }),
    }),
  updateOwnerAlias: (
    id: string,
    patch: { canonical?: string; add_members?: string[]; remove_members?: string[] },
  ) =>
    request<OwnerAlias | { deleted: true; id: string }>(
      `/owners/aliases/${encodeURIComponent(id)}`,
      { method: "PATCH", body: JSON.stringify(patch) },
    ),
  deleteOwnerAlias: (id: string) =>
    request<{ ok: boolean }>(
      `/owners/aliases/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getOwnerSuggestions: () =>
    request<{ groups: OwnerSuggestionGroup[] }>("/owners/suggestions"),
  rejectOwnerSuggestion: (a: string, b: string) =>
    request<{ ok: boolean }>("/owners/suggestions/reject", {
      method: "POST",
      body: JSON.stringify({ a, b }),
    }),
  // Daily Briefing (Today view). User pastes their M365 Copilot
  // scheduled-prompt output; backend LLM-parses it and stores one
  // briefing per calendar date. Re-import preserves any action items
  // already checked off this morning.
  getTodayBriefing: () => request<DailyBriefing | Record<string, never>>("/briefing/today"),
  importBriefing: (text: string, date?: string) =>
    request<DailyBriefing>("/briefing/import", {
      method: "POST",
      body: JSON.stringify({ text, ...(date ? { date } : {}) }),
    }),
  setBriefingActionDone: (date: string, actionId: string, done: boolean) =>
    request<DailyBriefing>(
      `/briefing/${encodeURIComponent(date)}/actions/${encodeURIComponent(actionId)}`,
      { method: "PATCH", body: JSON.stringify({ done }) }),
};
