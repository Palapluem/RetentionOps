import {
  type Cohort,
  type JobPage,
  number,
  shortDate,
  timestamp,
  type WorkspaceData,
} from "../lib/data";
import type { components } from "../lib/schema";
import { ScrollArea } from "./scroll-area";

type Run = JobPage["items"][number];
type Counts = components["schemas"]["WindowCounts"];
type Difference = components["schemas"]["CutoffDifference"];
const digest = /^[a-f0-9]{64}$/;
const cutoffs = ["2026-06-30", "2026-07-31", "2026-08-31", "2026-09-30"];

function validCounts(row: Counts) {
  return (
    row &&
    Number.isSafeInteger(row.eligible) &&
    row.eligible >= 0 &&
    row.eligible <= 11_100_000 &&
    Number.isSafeInteger(row.active_days) &&
    row.active_days >= 0 &&
    row.active_days <= 90 * row.eligible
  );
}

function validDifference(row: Difference) {
  if (!row || !validCounts(row.producer) || !validCounts(row.received)) return false;
  const { producer, received, kind } = row;
  if (kind === "population") return producer.eligible > 0 || received.eligible > 0;
  if (producer.eligible !== received.eligible) return false;
  if (kind === "day_total") return producer.active_days !== received.active_days;
  return (
    kind === "day_pattern" &&
    producer.active_days === received.active_days &&
    producer.active_days > 0 &&
    producer.active_days < producer.eligible * 90
  );
}

function diagnostic(run: Run) {
  const evidence = run.activity_failure;
  if (
    !evidence ||
    run.mode !== "event-source" ||
    run.state !== "failed" ||
    run.error_type !== "ActivityDeliveryMismatch" ||
    !run.finished_at ||
    run.model_version !== null ||
    run.output_rows !== null ||
    typeof evidence.source_release_id !== "string" ||
    typeof evidence.receipt_sha256 !== "string" ||
    !/^[a-z][a-z0-9-]{0,39}-[a-f0-9]{64}$/.test(evidence.source_release_id) ||
    !digest.test(evidence.receipt_sha256)
  )
    return null;
  const rows = evidence.differences;
  if (!Array.isArray(rows) || !rows.length || rows.length > cutoffs.length) return null;
  let previous = -1;
  for (const row of rows) {
    if (!validDifference(row)) return null;
    const index = cutoffs.indexOf(row.cutoff);
    if (index <= previous) return null;
    previous = index;
  }
  return evidence;
}

const guidance = {
  population: "Check which subscriptions were eligible and when each plan started.",
  day_total: "Check missing or extra dates and late corrections.",
  day_pattern: "Compare which dates belong to each subscriber.",
};

function change(kind: Difference["kind"], delta: number) {
  if (kind === "day_pattern") return "Same total, different dates or subscribers";
  if (delta === 0) return "Eligibility or exposure changed";
  const unit = kind === "population" ? "eligible subscriber" : "active day";
  const count = Math.abs(delta);
  return `${number(count)} ${delta < 0 ? "fewer" : "more"} ${unit}${count === 1 ? "" : "s"}`;
}

export function ReplayDifferences({ runs }: { runs: Run[] }) {
  return runs.map((run, index) => {
    const evidence = diagnostic(run);
    if (!evidence) return null;
    const count = evidence.differences.length;
    return (
      <details className="replay-differences" key={run.run_id} open={index === 0}>
        <summary>
          Failed replay {run.run_id.slice(0, 8)} · {timestamp(run.started_at)} ·{" "}
          {count === 1 ? "1 cutoff differs" : `${count} cutoffs differ`}
        </summary>
        <dl>
          {evidence.differences.map(({ cutoff, kind, producer, received }) => {
            const field = kind === "population" ? "eligible" : "active_days";
            const unit = kind === "population" ? "Eligible subscribers" : "Active days";
            return (
              <div key={cutoff}>
                <dt>{shortDate(cutoff)}</dt>
                <dd>
                  <strong>{change(kind, received[field] - producer[field])}</strong>
                  <span className="replay-counts">
                    {unit}:{" "}
                    <span>
                      {number(producer[field])} producer · {number(received[field])} received
                    </span>
                  </span>
                </dd>
                <dd>{guidance[kind]}</dd>
              </div>
            );
          })}
        </dl>
        <p className="caption">
          Each window covers up to 90 days. A subscriber’s active day can appear in more than one
          window. Do not add these totals.
        </p>
        <p>
          Check the original export and receipt. Ingest the corrected delivery and run{" "}
          <code>check-activity</code> before replaying.
        </p>
        <details className="replay-ids">
          <summary>Failed attempt identifiers</summary>
          <dl className="lineage">
            <dt>Run ID</dt>
            <dd>
              <code>{run.run_id}</code>
            </dd>
            <dt>Received source</dt>
            <dd>
              <code>{evidence.source_release_id}</code>
            </dd>
            <dt>Producer receipt SHA-256</dt>
            <dd>
              <code>{evidence.receipt_sha256}</code>
            </dd>
          </dl>
        </details>
      </details>
    );
  });
}

export function ActivityCheck({
  status,
  cohorts,
}: {
  status: WorkspaceData["status"];
  cohorts: Cohort[];
}) {
  const a = status.event_release_id ? status.activity : null;
  const rows = a?.cutoffs;
  const matched =
    a?.delivery === "matched" &&
    typeof a.receipt_sha256 === "string" &&
    digest.test(a.receipt_sha256);
  const invalid =
    (a && !matched && (a.delivery !== "not_checked" || a.receipt_sha256 !== null)) ||
    (rows != null &&
      (!matched ||
        !Array.isArray(rows) ||
        rows.length !== cutoffs.length ||
        rows.length !== cohorts.length ||
        a?.scored !== cohorts.at(-1)?.eligible ||
        rows.some((row, i) => {
          const cohort = cohorts[i];
          const days30 = Math.round(cohort.mean_active_days * cohort.eligible);
          return (
            !validCounts(row) ||
            row.cutoff !== cutoffs[i] ||
            row.cutoff !== cohort.as_of_date ||
            row.eligible !== cohort.eligible ||
            row.eligible < 1 ||
            !Number.isSafeInteger(days30) ||
            row.active_days < days30 ||
            row.active_days > days30 + 60 * row.eligible
          );
        })));
  return (
    <section className="panel activity-check" aria-labelledby="delivery-title">
      <h2 id="delivery-title">Activity delivery</h2>
      {invalid ? (
        <p role="alert">
          Activity evidence does not reconcile with this release. Refresh to check again.
        </p>
      ) : a ? (
        <>
          <p className="caption">
            {matched
              ? "Activity dates match the supplied producer receipt."
              : "Not checked against a producer receipt. A watermark alone cannot confirm activity delivery."}
          </p>
          <dl className="lineage">
            <dt>At least 30 days of exposure</dt>
            <dd>
              {number(a.comparable)} of {number(a.scored)}
            </dd>
            <dt>No activity in 30 days</dt>
            <dd>{number(a.silent_30d)}</dd>
            <dt>Activity down ≥30 pp</dt>
            <dd>{number(a.sharp_decline)}</dd>
          </dl>
          <p className="caption">
            Last 7 days vs preceding 23, using active-day shares. Both counts exclude shorter plans.
            A decline alone cannot distinguish missing data from inactivity.
          </p>
          {rows && (
            <details className="matched-cutoffs">
              <summary>Matched activity by cutoff</summary>
              <ScrollArea label="Matched activity windows">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Cutoff</th>
                      <th scope="col">Eligible</th>
                      <th scope="col">Active days</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.cutoff}>
                        <th scope="row">{shortDate(row.cutoff)}</th>
                        <td>{number(row.eligible)}</td>
                        <td>{number(row.active_days)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </ScrollArea>
              <p className="caption">
                Each subscriber counts once per active date in the preceding 90 days, starting no
                earlier than their plan. Windows overlap.
              </p>
            </details>
          )}
          {matched && (
            <details>
              <summary>Producer receipt SHA-256</summary>
              <code>{a.receipt_sha256}</code>
            </details>
          )}
        </>
      ) : (
        <p className="caption">
          {status.event_release_id
            ? "Activity evidence was not recorded for this release."
            : "Snapshot inputs have no daily activity feed to check."}
        </p>
      )}
    </section>
  );
}
