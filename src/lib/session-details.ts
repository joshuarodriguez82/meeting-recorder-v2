/**
 * The four details of a recording that its form can change while it runs.
 */
export interface SessionDetails {
  display_name: string;
  client: string;
  project: string;
  template: string;
}

const FIELDS = ["display_name", "client", "project", "template"] as const;

/**
 * What the form changed since `saved`, or null for nothing. A client or
 * project can be emptied; a name or template cannot, a meeting always has
 * them.
 */
export function changedDetails(
  saved: SessionDetails,
  form: SessionDetails,
): Partial<SessionDetails> | null {
  const edits: Partial<SessionDetails> = {};
  for (const f of FIELDS) {
    if (form[f] === saved[f]) continue;
    if (!form[f].trim() && (f === "display_name" || f === "template")) continue;
    edits[f] = form[f];
  }
  return Object.keys(edits).length ? edits : null;
}

/**
 * The form once the session's own details have arrived: those, except for a
 * field that was edited while they were on their way. A client that was
 * picked meanwhile brings its project along, empty or not.
 *
 * `prepared`: the form was filled in for this very meeting, and then the
 * calendar started it. What was filled in counts where the session has
 * nothing.
 */
export function mergeDetails(
  before: SessionDetails | null,
  form: SessionDetails,
  stored: SessionDetails,
  prepared = false,
): SessionDetails {
  const merged = { ...stored };
  if (!before) return merged;
  for (const f of FIELDS) {
    if (form[f] !== before[f]) merged[f] = form[f];
  }
  if (form.client !== before.client) merged.project = form.project;
  if (prepared) {
    merged.client ||= form.client;
    if (merged.client === form.client) merged.project ||= form.project;
  }
  return merged;
}
