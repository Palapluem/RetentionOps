import type { Cohort, WorkspaceData } from "./data";
import policy from "./input-drift-policy.json";
import type { components } from "./schema";

type Feature = components["schemas"]["FeatureShift"];
export type InputDrift = components["schemas"]["InputDrift"];
const names = Object.keys(policy.edges);
const threshold = policy.review_percent / 100;
const partitions = ["train", "train", "validation", "test"];

function same<T>(actual: T[], expected: T[]) {
  return (
    Array.isArray(actual) &&
    actual.length === expected.length &&
    actual.every((x, i) => x === expected[i])
  );
}

function histogram(counts: number[], bins: number, rows: number) {
  return (
    Array.isArray(counts) &&
    counts.length === bins &&
    counts.every((n) => Number.isSafeInteger(n) && n >= 0 && n <= rows) &&
    counts.reduce((sum, n) => sum + n, 0) === rows
  );
}

function validShift(row: Feature, i: number, reference: number, observed: number) {
  if (!row || row.feature !== names[i]) return false;
  const edges = policy.edges[row.feature];
  const a = row.reference_counts;
  const b = row.observed_counts;
  if (
    !same(row.edges, edges) ||
    !histogram(a, edges.length + 1, reference) ||
    !histogram(b, edges.length + 1, observed)
  )
    return false;
  // Counts are bounded by the synthetic ID domain. All integer products below fit exactly.
  const sum = a.reduce((n, x, j) => n + Math.abs(x * observed - b[j] * reference), 0);
  const distance = sum / (2 * reference * observed);
  const review = distance >= threshold;
  return row.distance === distance && row.review === review;
}

/** Never paint a partial or inconsistent comparison as below the review threshold. */
export function validDrift(status: WorkspaceData["status"], cohorts: Cohort[], drift: InputDrift) {
  const { reference, comparisons } = drift;
  if (
    !status.event_release_id ||
    !same(status.features, names) ||
    drift.schema_version !== policy.schema_version ||
    drift.minimum_rows !== policy.minimum_rows ||
    drift.review_percent !== policy.review_percent ||
    !Array.isArray(reference) ||
    reference.length !== 2 ||
    !Array.isArray(comparisons) ||
    comparisons.length !== 2 ||
    !Array.isArray(cohorts) ||
    cohorts.length !== 4
  )
    return false;
  const months = [...reference, ...comparisons];
  if (
    !months.every(
      (row, i) =>
        row &&
        row.cutoff === policy.cutoffs[i] &&
        cohorts[i]?.as_of_date === row.cutoff &&
        cohorts[i].partition === partitions[i] &&
        Number.isSafeInteger(row.rows) &&
        row.rows > 0 &&
        row.rows <= 11_100_000 &&
        row.rows === cohorts[i].eligible,
    ) ||
    months.reduce((sum, row) => sum + row.rows, 0) !== status.quality?.eligible_rows
  )
    return false;
  const supported = reference.every((m) => m.rows >= policy.minimum_rows);
  const n = reference[0].rows + reference[1].rows;
  for (const month of comparisons) {
    const change = (2 * month.rows - n) / n;
    const expected = supported && month.rows >= policy.minimum_rows ? names.length : 0;
    if (
      month.volume_change !== (supported ? change : null) ||
      month.volume_review !== (supported ? Math.abs(change) >= threshold : null) ||
      !Array.isArray(month.features) ||
      month.features.length !== expected ||
      !month.features.every((f, i) => validShift(f, i, n, month.rows))
    )
      return false;
  }
  const [a, b] = comparisons;
  return (
    !a.features.length ||
    !b.features.length ||
    a.features.every((f, i) => same(f.reference_counts, b.features[i].reference_counts))
  );
}

export function reviewCount(report: InputDrift) {
  return report.comparisons.reduce(
    (sum, m) => sum + Number(m.volume_review) + m.features.filter((f) => f.review).length,
    0,
  );
}
