/** What to say when "Draft follow-up emails" is done. */

import type { api } from "@/lib/api";

export type FollowUpResult = Awaited<ReturnType<typeof api.followUpDrafts>>;

export interface FollowUpNotice {
  kind: "success" | "warning" | "info";
  title: string;
  description?: string;
}

// Nothing was drafted, by the backend's `state`
// (services/follow_up_owners.py). Nothing to read, could not read it,
// and read it but every owner is a group are three different things.
const NOTHING: Record<string, string> = {
  no_action_items: "No action items to draft from",
  unreadable_format: "Couldn't read the action-item format",
  generic_owners_only: "No individual owners to write to",
  unsupported_platform: "Follow-up drafts aren't available on this platform",
};

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/**
 * A draft is a message in a mailbox. A compose link is a web address and
 * nothing more, so it is never called a draft. Either can lack an
 * address, and a run with some that cannot be sent is not a plain
 * success.
 */
export function followUpNotice(r: FollowUpResult): FollowUpNotice {
  const links = r.artifact === "compose_link";
  const made = links ? (r.compose_links ?? []).length : r.drafts_created;
  if (!made) {
    return {
      kind: "info",
      title: NOTHING[r.state]
        ?? (links ? "No follow-up emails prepared" : "No follow-up drafts created"),
      description: r.message || undefined,
    };
  }
  const stuck = r.unaddressed ?? 0;
  const what = links
    ? `${plural(made, "follow-up email")} ready to open`
    : stuck ? `${plural(made, "draft")} created` : `${plural(made, "Outlook draft")} created`;
  return {
    kind: stuck ? "warning" : "success",
    title: stuck ? `${what}, ${stuck} need${stuck === 1 ? "s" : ""} a recipient` : what,
    description: links
      ? r.message
      : (r.source === "commitments" ? "Owners came from this meeting's tracked commitments. " : "")
        + (r.message || "Check your Drafts folder in Classic Outlook."),
  };
}
