import type { Cohort, WorkspaceData } from "./data";
import policy from "./input-drift-policy.json";
import type { components } from "./schema";

export type Revisions = components["schemas"]["InputRevisions"];
type CountChange = components["schemas"]["CountChange"];

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function validChange(row: CountChange, eligible: number) {
  if (!row) return false;
  const {
    at_cutoff: before,
    at_freeze: after,
    higher_rows: up,
    lower_rows: down,
    added,
    removed,
  } = row;
  return (
    [before, after, up, down, added, removed].every(count) &&
    up + down <= eligible &&
    up <= added &&
    down <= removed &&
    Boolean(up) === Boolean(added) &&
    Boolean(down) === Boolean(removed) &&
    before >= removed &&
    before - removed === after - added
  );
}

/** Reconcile what the response exposes, without inferring individual histories from totals. */
export function validRevisions(
  status: WorkspaceData["status"],
  cohorts: Cohort[],
  report: Revisions,
) {
  const total = status.quality?.logical_events;
  const feeds = status.source_delivery?.feeds;
  if (
    !status.event_release_id ||
    !status.input_drift ||
    !count(total) ||
    report.schema_version !== "event-input-revisions-v1" ||
    typeof report.freeze !== "string" ||
    report.freeze !== status.evaluation_freeze ||
    report.freeze !== status.quality.freeze ||
    !Array.isArray(report.cutoffs) ||
    report.cutoffs.length !== policy.cutoffs.length ||
    !Array.isArray(cohorts) ||
    cohorts.length !== report.cutoffs.length ||
    (status.source_delivery != null && !Array.isArray(feeds))
  )
    return false;
  const activities = feeds?.find((f) => f?.feed === "activity")?.logical_events;
  const payments = feeds?.find((f) => f?.feed === "payment_failed")?.logical_events;
  let rows = 0;
  for (const [i, month] of report.cutoffs.entries()) {
    const cohort = cohorts[i];
    if (
      !month ||
      !cohort ||
      month.cutoff !== policy.cutoffs[i] ||
      month.cutoff !== cohort.as_of_date ||
      month.eligible !== cohort.eligible ||
      !count(month.eligible) ||
      month.eligible < 1 ||
      month.eligible > 11_100_000 ||
      !count(month.changed_rows)
    )
      return false;
    const { active_days_30d: a, payment_failures_90d: p, eligible, changed_rows: changed } = month;
    if (!validChange(a, eligible) || !validChange(p, eligible)) return false;
    const ac = a.higher_rows + a.lower_rows;
    const pc = p.higher_rows + p.lower_rows;
    const days = a.at_cutoff + a.added;
    const failures = p.at_cutoff + p.added;
    if (
      changed < Math.max(ac, pc) ||
      changed > Math.min(eligible, ac + pc) ||
      a.at_cutoff / eligible !== cohort.mean_active_days ||
      days > 30 * eligible ||
      a.added > 30 * a.higher_rows ||
      a.removed > 30 * a.lower_rows ||
      days + failures + eligible > total ||
      (feeds &&
        (!count(activities) || !count(payments) || days > activities || failures > payments))
    )
      return false;
    rows += eligible;
  }
  return rows === status.quality.eligible_rows;
}
