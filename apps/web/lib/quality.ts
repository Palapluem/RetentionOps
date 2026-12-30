import type { SystemData } from "./data";
import policy from "./quality-policy.json";
import type { components } from "./schema";
import { digest, feedNames } from "./source-delivery";

export type Review = components["schemas"]["QualityReview"];
type Finding = Review["findings"][number];
const ordered = Object.keys(policy.rules) as Finding[];
const feeds = Object.keys(feedNames);

export function day(value: string) {
  return (
    typeof value === "string" &&
    /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) &&
    value >= "0001-01-01" &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().startsWith(value)
  );
}

function count(value: number) {
  return Number.isSafeInteger(value) && value >= 0;
}

function gap(later: string, earlier: string) {
  return Math.max(0, (Date.parse(later) - Date.parse(earlier)) / 86400000);
}

// The observation has only ASCII text, integers, booleans and null. Match canonical_hash
// including its sorted keys and spaces. The disposition is derived, not part of that hash.
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(", ")}]`;
  if (value && typeof value === "object") {
    const fields = Object.entries(value).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    return `{${fields.map(([key, v]) => `${JSON.stringify(key)}: ${canonical(v)}`).join(", ")}}`;
  }
  return JSON.stringify(value);
}

function reconcileBatch(review: Review, reasons: Set<string>) {
  const { checks, freshness: fresh } = review;
  const batch = fresh.delivery;
  if (!checks || !batch) return false;
  const target = fresh.expected_through;
  const received = batch.received_on;
  if (
    !day(received) ||
    !day(batch.complete_through) ||
    !day(checks.freeze) ||
    received > fresh.observed_on ||
    batch.complete_through > received ||
    checks.freeze > received ||
    typeof batch.source_release_id !== "string" ||
    !batch.source_release_id.startsWith(`${fresh.source_id}-`) ||
    !digest(batch.source_release_id.slice(fresh.source_id.length + 1)) ||
    !Array.isArray(batch.feeds) ||
    batch.feeds.length !== feeds.length ||
    batch.received_late_days !== gap(received, fresh.due_on) ||
    batch.export_gap_days !== gap(target, batch.complete_through)
  )
    return false;
  if (batch.received_late_days) reasons.add("late_receipt");
  if (batch.export_gap_days) reasons.add("export_behind");
  for (const [i, item] of batch.feeds.entries()) {
    if (item.feed !== feeds[i] || !count(item.revisions)) return false;
    const { last_occurred_at: event, last_available_at: known, through } = item;
    if (
      item.revisions === 0
        ? event !== null || known !== null
        : !event ||
          !known ||
          !day(event) ||
          !day(known) ||
          event > known ||
          known > batch.complete_through
    )
      return false;
    if (through !== null && (!day(through) || through > received)) return false;
    const missing = through === null ? null : gap(target, through);
    if (
      missing !== item.gap_days ||
      item.state !== (missing === null ? "unreported" : missing ? "behind" : "covered")
    )
      return false;
    if (item.state !== "covered") reasons.add(`${item.feed}_${item.state}`);
  }
  const incomplete = batch.export_gap_days || batch.feeds.some((f) => f.state !== "covered");
  const state = incomplete
    ? fresh.observed_on < fresh.due_on
      ? "pending"
      : "overdue"
    : batch.received_late_days
      ? "late"
      : "covered";
  if (state !== fresh.state) return false;
  if (state === "pending") {
    reasons.clear();
    reasons.add("pending");
  }
  const matched = checks.outcome === "matched";
  if (
    matched
      ? !digest(checks.receipt_sha256) || checks.freeze > batch.complete_through
      : checks.receipt_sha256 !== null ||
        !["receipt_rejected", "label_embargo", "invalid_inputs"].includes(checks.outcome)
  )
    return false;
  if (!matched) reasons.add(checks.outcome);
  for (const key of ["limited_support", "input_shift", "count_changes"] as const) {
    if (matched ? typeof checks[key] !== "boolean" : checks[key] !== null) return false;
    if (checks[key]) reasons.add(key);
  }
  const s = checks.signals;
  const [plans, activity, payments] = batch.feeds;
  if (
    ![
      s.similar_plan_groups,
      s.high_fee_plans,
      s.high_payment_days,
      s.multiple_payment_days,
      s.repeated_activity_days,
    ].every(count) ||
    2 * s.similar_plan_groups > plans.revisions ||
    s.high_fee_plans > plans.revisions ||
    2 * s.repeated_activity_days > activity.revisions ||
    s.high_payment_days > s.multiple_payment_days ||
    2 * s.multiple_payment_days + (policy.highPayments - 2) * s.high_payment_days >
      payments.revisions ||
    batch.feeds.every((f) => !f.revisions)
  )
    return false;
  for (const key of ["similar_plan_groups", "high_fee_plans", "high_payment_days"] as const) {
    if (s[key]) reasons.add(key);
  }
  return true;
}

async function validReview(review: Review) {
  const { policy_version, freshness, checks, run_id, findings, action } = review;
  if (
    policy_version !== policy.version ||
    !digest(run_id) ||
    !Array.isArray(findings) ||
    freshness.source_type !== "SYNTHETIC" ||
    freshness.schema_version !== "source-freshness-v1" ||
    typeof freshness.source_id !== "string" ||
    !/^[a-z][a-z0-9-]{0,39}$/.test(freshness.source_id) ||
    ![freshness.expected_through, freshness.due_on, freshness.observed_on].every(day) ||
    freshness.expected_through > freshness.due_on ||
    freshness.expected_through > freshness.observed_on
  )
    return false;
  const reasons = new Set<string>();
  if (freshness.delivery === null) {
    const pending = freshness.observed_on < freshness.due_on;
    if (checks !== null || freshness.state !== (pending ? "pending" : "overdue")) return false;
    reasons.add(pending ? "pending" : "missing_delivery");
  } else if (!reconcileBatch(review, reasons)) return false;
  const expected = ordered.filter((key) => reasons.has(key));
  const quarantine =
    freshness.delivery && (action === "hold" || action === "reject")
      ? freshness.delivery.source_release_id
      : null;
  if (
    findings.length !== expected.length ||
    findings.some((key, i) => key !== expected[i]) ||
    action !== (expected.length ? policy.rules[expected[0]] : "checks_met") ||
    review.quarantine_ref !== quarantine
  )
    return false;
  const bytes = new TextEncoder().encode(canonical({ policy_version, freshness, checks }));
  if (bytes.length > 8192) return false;
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, (n) => n.toString(16).padStart(2, "0")).join("") === run_id;
}

export async function verifiedReviews(rows: SystemData["quality_reviews"]) {
  try {
    if (
      !Array.isArray(rows) ||
      rows.length > 10 ||
      new Set(rows.map((r) => r.run_id)).size !== rows.length
    )
      return null;
    return (await Promise.all(rows.map(validReview))).every(Boolean) ? rows : null;
  } catch {
    // A malformed observation must not hide the independently verified publication.
    return null;
  }
}
