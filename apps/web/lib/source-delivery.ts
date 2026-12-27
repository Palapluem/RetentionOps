import type { WorkspaceData } from "./data";
import type { components } from "./schema";

type Status = WorkspaceData["status"];
type Source = components["schemas"]["SourceDelivery"];
type Failure = components["schemas"]["SourceDiagnostic"];
const order = ["subscription", "activity", "payment_failed", "renewal", "cancellation"];
export const feedNames = {
  subscription: "Subscriptions",
  activity: "Activity",
  payment_failed: "Failed payments",
  renewal: "Renewals",
  cancellation: "Cancellations",
};

function count(n: number) {
  return Number.isSafeInteger(n) && n >= 0;
}

export function digest(value: unknown) {
  return typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
}

// Call only after reconciling the activity windows with this release's cohorts.
export function validSource(source: Source, status: Status) {
  const windows = status.activity?.cutoffs;
  const rows = source.feeds;
  if (
    !windows?.length ||
    source.schema_version !== "source-delivery-v1" ||
    source.delivery !== "matched" ||
    !digest(source.receipt_sha256) ||
    source.activity_receipt_sha256 !== status.activity?.receipt_sha256 ||
    !Array.isArray(rows) ||
    rows.length !== order.length
  )
    return false;
  let revisions = 0;
  let events = 0;
  for (const [i, row] of rows.entries()) {
    if (
      !row ||
      row.feed !== order[i] ||
      !count(row.revisions) ||
      !count(row.logical_events) ||
      row.logical_events > row.revisions ||
      (row.logical_events === 0 && row.revisions > 0)
    )
      return false;
    revisions += row.revisions;
    events += row.logical_events;
  }
  const [plans, activity] = rows;
  return (
    count(revisions) &&
    revisions === status.quality?.input_event_revisions &&
    events === status.quality?.logical_events &&
    windows.reduce((n, w) => n + w.eligible, 0) <= plans.revisions &&
    windows.every(
      (w) => w.eligible <= plans.logical_events && w.active_days <= activity.logical_events,
    )
  );
}

export function validFeedDifferences({ differences, cutoffs }: Failure) {
  if (!Array.isArray(differences) || !differences.length || differences.length > order.length)
    return false;
  let previous = -1;
  for (const row of differences) {
    if (!row || !count(row.producer) || !count(row.received) || !(row.producer || row.received))
      return false;
    const index = order.indexOf(row.feed);
    if (
      index <= previous ||
      !["volume", "keys", "payload"].includes(row.reason) ||
      (row.reason === "volume") !== (row.producer !== row.received)
    )
      return false;
    previous = index;
  }
  const plans = differences.some((d) => d.feed === "subscription");
  return (
    plans ||
    !cutoffs.length ||
    (differences.some((d) => d.feed === "activity") &&
      !cutoffs.some((d) => d.kind === "population"))
  );
}
