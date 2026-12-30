import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { number, type SystemData, shortDate } from "../lib/data";
import { compareObservation, consistentTrace, type Trace } from "../lib/lineage";
import type { Review } from "../lib/quality";
import { activityState } from "./activity-delivery";
import { focusLinkedSection } from "./scroll-area";

export function verifiedTrace(data: SystemData) {
  const { release_lineage: trace, active_release: status, quality_summary: q } = data;
  try {
    if (
      !status ||
      !q ||
      !trace ||
      !consistentTrace(data, trace) ||
      activityState({ status, cohorts: q.cohorts }).invalid
    )
      return null;
    return trace;
  } catch {
    // Do not use an unverified comparison to hide the separately published scores.
    return null;
  }
}

const scope = {
  full: "Full producer receipt",
  activity_only: "Activity receipt only",
  not_checked: "No producer receipt",
};
const labels = ["Candidates", "Excluded", "Eligible", "Latest label", "Deadline", "Time left"];
function Months({ trace }: { trace: Trace }) {
  const rows = trace.cutoffs.map((row) => ({
    cutoff: shortDate(row.cutoff),
    partition: row.partition,
    values: [
      number(trace.source_customers),
      number(row.excluded),
      number(row.eligible),
      shortDate(row.last_label_available_at),
      shortDate(row.deadline),
      row.slack_days === 0
        ? "On deadline"
        : `${number(row.slack_days)} ${row.slack_days === 1 ? "day" : "days"}`,
    ],
  }));
  return (
    <>
      <table className="trace-table" aria-label="Opportunity counts and label deadlines">
        <thead>
          <tr>
            <th scope="col">Cutoff</th>
            {labels.map((label) => (
              <th key={label} scope="col">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.cutoff} data-partition={row.partition}>
              <th scope="row">
                {row.cutoff} <small>{row.partition}</small>
              </th>
              {row.values.map((value, i) => (
                <td key={labels[i]}>{value}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <ol className="trace-months" aria-label="Opportunity counts and label deadlines">
        {rows.map((row) => (
          <li key={row.cutoff} data-partition={row.partition}>
            <h3>
              {row.cutoff} <small>{row.partition}</small>
            </h3>
            <dl>
              {row.values.map((value, i) => (
                <div key={labels[i]}>
                  <dt>{labels[i]}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ol>
    </>
  );
}

function useQueueDepth() {
  const value = Number(useSearchParams().get("depth"));
  return value >= 5 && value <= 100 && value % 5 === 0 ? value : 10;
}

export function QueueLineage({ data }: { data: SystemData }) {
  const trace = data.release_lineage;
  const depth = useQueueDepth();
  const active = data.active_release;
  return (
    <section
      className="panel queue-trace"
      aria-labelledby="queue-title"
      id="queue-lineage"
      tabIndex={-1}
      ref={focusLinkedSection}
    >
      <div className="section-heading">
        <div>
          <h2 id="queue-title">Published queue</h2>
          {trace && (
            <p className="caption">
              {number(trace.source_revisions)} event revisions across{" "}
              {number(trace.source_customers)} subscribers. {scope[trace.transport]}.
            </p>
          )}
        </div>
        {trace && (
          <a
            className="text-link"
            href={`/?model_version=${trace.model_version}&depth=${depth}#queue-lineage`}
          >
            Pin this queue
          </a>
        )}
      </div>
      {trace ? (
        <>
          <Months trace={trace} />
          <div className="trace-total">
            <p>
              {number(trace.source_customers * trace.cutoffs.length)} opportunities −{" "}
              {number(trace.excluded_rows)} excluded ={" "}
              <strong>{number(trace.feature_rows)} eligible</strong>. Only the{" "}
              {number(trace.scored_rows)} test subscribers received scores.
            </p>
            <Link
              className="text-link"
              href={`/risk?top_pct=${depth}&model_version=${trace.model_version}`}
            >
              Open top {depth}% · {number(Math.ceil((trace.scored_rows * depth) / 100))} subscribers
            </Link>
          </div>
          <p className="caption">
            Each month starts with every subscriber in the export. We exclude those without a
            qualifying plan known at cutoff. Labels can arrive on the deadline. The last deadline is
            the evaluation freeze.
          </p>
          <details className="quality-refs">
            <summary>Feature release and local file check</summary>
            <p>
              Event release: <code>{trace.event_release_id}</code>
            </p>
            <p>Evaluation freeze: {shortDate(trace.evaluation_freeze)}</p>
            <p>
              Feature release: <code>{trace.feature_release_id}</code>
            </p>
            {trace.receipt_sha256 && (
              <p>
                Publication receipt: <code>{trace.receipt_sha256}</code>
              </p>
            )}
            <p>
              This view uses published records. To check the original files, run this read-only
              command from the demo root
              {trace.receipt_sha256 ? " with the original producer receipt" : ""}:
            </p>
            <p>
              <code>
                retentionops check-lineage --model-version {trace.model_version}
                {trace.transport === "full"
                  ? ' --source-receipt "$RECEIPT"'
                  : trace.transport === "activity_only"
                    ? ' --activity-receipt "$RECEIPT"'
                    : ""}
              </code>
            </p>
          </details>
        </>
      ) : (
        <p className="caption">
          {!active?.event_release_id
            ? "Snapshot source. No event exclusions or delivery comparison are available."
            : !active.input_revisions || !active.publication_sha256
              ? "Earlier release. No comparable event lineage was recorded."
              : "Queue lineage could not be verified. Check the publication before sharing a handoff."}
        </p>
      )}
    </section>
  );
}

export function ObservationComparison({ data, review }: { data: SystemData; review: Review }) {
  const result = compareObservation(data, review);
  if (!result)
    return (
      <p className="caption">
        {review.freshness.delivery
          ? "No verified event queue to compare."
          : "No received release to compare with published scores."}
      </p>
    );
  return (
    <div className="trace-match" aria-live="polite">
      <h3>
        {!result.consistent
          ? "Conflicting delivery totals"
          : result.match
            ? "Same inputs as the published queue"
            : "Not an exact publication match"}
      </h3>
      <p>
        {result.sameRelease ? "Same event release" : "Different event release"} ·{" "}
        {result.sameFreeze ? "Same freeze" : "Different freeze"} · {result.proof}
      </p>
      <p className="caption">
        {!result.consistent
          ? "Check the original controls before using this comparison."
          : "This compares inputs only. The observation did not authorize publication."}
      </p>
    </div>
  );
}

export function Handoff({ data, review }: { data: SystemData; review: Review }) {
  const depth = useQueueDepth();
  const trace = data.release_lineage;
  if (!trace) return null;
  if (data.quality_reviews?.[0]?.run_id !== review.run_id)
    return (
      <p className="caption">
        Earlier observation. Select the last recorded check to pin a handoff.
      </p>
    );
  return (
    <p className="handoff">
      <a
        className="text-link"
        href={`/?model_version=${trace.model_version}&quality_run=${review.run_id}&depth=${depth}#quality-center`}
      >
        Pin queue and observation
      </a>{" "}
      <span className="caption">
        Share the resulting URL for the top {depth}%. It checks both versions when opened.
      </span>
    </p>
  );
}
