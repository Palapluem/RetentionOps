import type { SystemData } from "./data";
import { cutoffs } from "./input-drift-policy.json";
import { validRevisions } from "./input-revisions";
import { day, type Review } from "./quality";
import { digest, validSource } from "./source-delivery";

export type Trace = NonNullable<SystemData["release_lineage"]>;
const partitions = ["train", "train", "validation", "test"];
const days = (later: string, earlier: string) =>
  (Date.parse(later) - Date.parse(earlier)) / 86400000;
export const modelPin = (value: string) =>
  typeof value === "string" && /^synthetic-(?:logreg|lightgbm|hgb)-[a-f0-9]{64}$/.test(value);

// Verify the prefix independently: losing lineage must not hide a sound ranking.
export function validReviewCurve(data: SystemData) {
  const q = data.quality_summary;
  if (!q || !Array.isArray(q.review_curve) || q.review_curve.length !== 20) return false;
  const { test_cohort_rows: total, test_churned: churned } = q;
  if (
    !modelPin(q.model_version) ||
    q.model_version !== data.active_release?.model_version ||
    !Number.isSafeInteger(total) ||
    total !== q.scored_rows ||
    total !== data.scored_customers ||
    !Number.isSafeInteger(churned) ||
    churned <= 0 ||
    churned >= total
  )
    return false;
  let reviewed = 0;
  let captured = 0;
  for (const [i, point] of q.review_curve.entries()) {
    if (
      point?.top_pct !== 5 * (i + 1) ||
      point.reviewed !== Math.ceil((total * point.top_pct) / 100) ||
      !Number.isSafeInteger(point.captured) ||
      point.captured < captured ||
      point.captured - captured > point.reviewed - reviewed ||
      (point.top_pct === 10 &&
        (point.reviewed !== q.review_capacity || point.captured !== q.captured_churners))
    )
      return false;
    reviewed = point.reviewed;
    captured = point.captured;
  }
  return captured === churned;
}

// The API checks the stored rows. Reconcile the facts this response actually exposes.
export function consistentTrace(data: SystemData, trace: Trace) {
  const { active_release: active, quality_summary: q } = data;
  const {
    source_customers: customers,
    source_revisions: revisions,
    evaluation_freeze: freeze,
  } = trace;
  if (
    data.publication_state !== "ready" ||
    !active ||
    !q ||
    !active.input_revisions ||
    !active.activity ||
    trace.schema_version !== "release-lineage-v1" ||
    q.source_kind !== "event_derived" ||
    !modelPin(trace.model_version) ||
    trace.model_version !== active.model_version ||
    trace.model_version !== q.model_version ||
    ![trace.feature_release_id, trace.dataset_sha256, trace.publication_sha256].every(digest) ||
    trace.publication_sha256 !== active.publication_sha256 ||
    trace.dataset_sha256 !== active.dataset_sha256 ||
    active.source_release_id !== `synthetic-${trace.dataset_sha256}` ||
    active.source_release_id !== q.source_release_id ||
    typeof trace.event_release_id !== "string" ||
    !/^[a-z][a-z0-9-]{0,39}-[a-f0-9]{64}$/.test(trace.event_release_id) ||
    trace.event_release_id !== active.event_release_id ||
    !day(freeze) ||
    freeze !== active.evaluation_freeze ||
    freeze !== q.evaluation_freeze ||
    !active.source_complete_through ||
    !day(active.source_complete_through) ||
    active.source_complete_through < freeze ||
    q.source_complete_through !== active.source_complete_through ||
    data.score_cutoff !== cutoffs.at(-1) ||
    q.score_cutoff !== data.score_cutoff ||
    !Number.isSafeInteger(customers) ||
    customers < 1 ||
    customers > 11_100_000 ||
    customers !== active.quality.customers ||
    !Number.isSafeInteger(revisions) ||
    revisions < Math.max(customers, trace.feature_rows) ||
    revisions !== q.source_event_revisions ||
    revisions !== q.source_rows ||
    revisions !== active.quality.input_event_revisions ||
    customers * cutoffs.length !== q.candidate_opportunities ||
    q.candidate_opportunities !== active.quality.candidate_opportunities ||
    trace.feature_rows !== q.feature_rows ||
    trace.feature_rows !== q.eligible_rows ||
    trace.excluded_rows !== q.excluded_rows ||
    trace.excluded_rows !== active.quality.excluded_no_known_subscription ||
    trace.scored_rows !== q.scored_rows ||
    trace.scored_rows !== q.test_cohort_rows ||
    trace.scored_rows !== data.scored_customers ||
    trace.scored_rows !== active.activity.scored ||
    !Array.isArray(trace.cutoffs) ||
    trace.cutoffs.length !== cutoffs.length ||
    !validRevisions(active, q.cohorts, active.input_revisions)
  )
    return false;
  const delivery = active.source_delivery;
  if (delivery != null && !validSource(delivery, active)) return false;
  const receipt = delivery?.receipt_sha256 ?? active.activity.receipt_sha256;
  if (
    trace.transport !== (delivery ? "full" : receipt ? "activity_only" : "not_checked") ||
    trace.receipt_sha256 !== receipt
  )
    return false;
  let eligible = 0;
  for (const [i, row] of trace.cutoffs.entries()) {
    const deadline = cutoffs[i + 1] ?? freeze;
    const label = row.last_label_available_at;
    if (
      row.cutoff !== cutoffs[i] ||
      row.partition !== partitions[i] ||
      row.partition !== q.cohorts[i].partition ||
      row.eligible !== q.cohorts[i].eligible ||
      row.excluded !== customers - row.eligible ||
      row.excluded < 0 ||
      !day(label) ||
      days(label, row.cutoff) < 30 ||
      label > deadline ||
      label > freeze ||
      row.deadline !== deadline ||
      row.slack_days !== days(deadline, label)
    )
      return false;
    eligible += row.eligible;
  }
  return (
    eligible === trace.feature_rows &&
    trace.excluded_rows === customers * cutoffs.length - eligible &&
    trace.cutoffs.at(-1)?.eligible === trace.scored_rows
  );
}

export function compareObservation(data: SystemData, review: Review) {
  const trace = data.release_lineage;
  const batch = review.freshness.delivery;
  const checks = review.checks;
  const active = data.active_release;
  if (!trace || !active || !batch || !checks) return null;
  const sameRelease = trace.event_release_id === batch.source_release_id;
  const sameFreeze = trace.evaluation_freeze === checks.freeze;
  const full = active.source_delivery;
  const sameProof =
    trace.transport === "full" &&
    checks.outcome === "matched" &&
    trace.receipt_sha256 === checks.receipt_sha256;
  const inconsistent =
    (sameRelease || sameProof) &&
    (batch.complete_through !== active.source_complete_through ||
      batch.feeds.reduce((n, row) => n + row.revisions, 0) !== trace.source_revisions ||
      full?.feeds.some((feed, i) => feed.revisions !== batch.feeds[i].revisions));
  const proof =
    checks.outcome !== "matched"
      ? "No verified observation receipt"
      : trace.transport === "not_checked"
        ? "No publication receipt"
        : trace.transport === "activity_only"
          ? "Activity only at publication"
          : sameProof
            ? "Same full receipt"
            : "Different full receipt";
  return {
    sameRelease,
    sameFreeze,
    proof,
    consistent: !inconsistent,
    match: sameRelease && sameFreeze && sameProof && !inconsistent,
  };
}
