import type { SessionSummary } from "./api";
import { canonicalSubject } from "./upcoming";

type Past = Pick<SessionSummary, "client" | "project" | "attendees" | "started_at">;

function domains(addresses: readonly string[] | undefined): Set<string> {
  const out = new Set<string>();
  for (const a of addresses ?? []) {
    const at = typeof a === "string" ? a.lastIndexOf("@") : -1;
    const domain = at < 0 ? "" : a.slice(at + 1).trim().toLowerCase();
    if (domain) out.add(domain);
  }
  return out;
}

/**
 * The client a meeting is probably with: the one whose past meetings had
 * people from the same companies. Learned from what was tagged before,
 * with nothing to set up.
 *
 * The domain that is in most meetings is the user's own, and says nothing
 * about the client. Two clients that fit equally well give no answer.
 */
export function suggestClient(attendees: readonly string[], past: readonly Past[]): string | null {
  const here = domains(attendees);
  if (!here.size) return null;
  const known = past.map((s) => ({ client: s.client, domains: domains(s.attendees) }));

  const seen = new Map<string, number>();
  for (const s of known) for (const d of s.domains) seen.set(d, (seen.get(d) ?? 0) + 1);
  const own = [...seen].sort((a, b) => b[1] - a[1])[0]?.[0];

  const scores = new Map<string, number>();
  for (const s of known) {
    if (!s.client) continue;
    const shared = [...here].filter((d) => d !== own && s.domains.has(d)).length;
    if (shared) scores.set(s.client, (scores.get(s.client) ?? 0) + shared);
  }
  const [first, second] = [...scores].sort((a, b) => b[1] - a[1]);
  if (!first || first[1] === second?.[1]) return null;
  return first[0];
}

/** The project a client's latest meeting was about, or "". */
export function latestProject(client: string, past: readonly Past[]): string {
  return past.filter((s) => s.client === client && s.project)
    .sort((a, b) => (b.started_at || "").localeCompare(a.started_at || ""))[0]?.project ?? "";
}

/** What the last meeting of this name was tagged with. A series keeps
 *  its name, and an invite is sometimes a little longer than before. */
export function taggedBefore(
  subject: string, past: readonly (Pick<SessionSummary, "display_name"> & Past)[],
): { client: string; project: string } | null {
  const wanted = canonicalSubject(subject);
  if (!wanted) return null;
  const tagged = past.filter((s) => s.client || s.project)
    .map((s) => ({ s, name: canonicalSubject(s.display_name) }))
    .filter(({ name }) => name);
  const found = tagged.find(({ name }) => name === wanted)
    ?? tagged.find(({ name }) => name.includes(wanted) || wanted.includes(name));
  return found ? { client: found.s.client, project: found.s.project } : null;
}
