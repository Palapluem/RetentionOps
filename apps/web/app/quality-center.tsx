import Link from "next/link";
import { useState } from "react";
import { number, type SystemData, shortDate } from "../lib/data";
import type { Review } from "../lib/quality";
import policy from "../lib/quality-policy.json";
import { feedNames } from "../lib/source-delivery";
import { Handoff, ObservationComparison } from "./queue-lineage";
import { focusLinkedSection, ScrollArea } from "./scroll-area";

const actions = {
  reject: "Reject this input",
  hold: "Hold for the feed owner",
  wait: "Wait until the deadline",
  investigate: "Investigate before use",
  checks_met: "Recorded checks met",
};
const guidance = {
  reject:
    "Check the producer export, receipt and timing. Verify any corrected intake from the start.",
  hold: "Confirm arrival and coverage with the feed owner. Record the next check separately.",
  wait: "Check again at the close of the due date. Do not treat silence as coverage.",
  investigate: "Review these signals with the feed owner. Keep the original rows and scores.",
  checks_met:
    "This result applies only to the selected observation. It does not approve publication.",
};
const outcome = {
  receipt_rejected: "Full receipt rejected",
  label_embargo: "A label missed its monthly deadline",
  invalid_inputs: "Input inspection failed",
  matched: "Full receipt matched. Label deadlines met.",
};

export function QualityNotice({ data }: { data: SystemData }) {
  const latest = data.quality_reviews?.[0];
  if (!latest || latest.action === "checks_met") return null;
  const fresh = latest.freshness;
  return (
    <p className="notice input-advisory delivery-notice">
      <span>
        {actions[latest.action]}: {fresh.source_id} through {shortDate(fresh.expected_through)},
        checked {shortDate(fresh.observed_on)}.
      </span>
      <a href={`/?quality_run=${latest.run_id}#quality-center`}>Review this delivery</a>
    </p>
  );
}

function FeedLedger({ review }: { review: Review }) {
  const batch = review.freshness.delivery;
  if (!batch) return <p>The recipient reported no delivery. No rows were measured.</p>;
  return (
    <div>
      <h3>Coverage by feed</h3>
      <p className="caption">
        Export through {shortDate(batch.complete_through)}.{" "}
        {batch.export_gap_days > 0 &&
          `Export gap: ${number(batch.export_gap_days)} calendar ${batch.export_gap_days === 1 ? "day" : "days"}.`}
      </p>
      <ScrollArea label="Delivery controls">
        <table aria-label="Feed coverage at observation">
          <thead>
            <tr>
              <th scope="col">Feed</th>
              <th scope="col">Through</th>
              <th scope="col">Gap</th>
              <th scope="col">Revisions</th>
            </tr>
          </thead>
          <tbody>
            {batch.feeds.map((row) => (
              <tr key={row.feed}>
                <th scope="row">{feedNames[row.feed]}</th>
                <td>{row.through ? shortDate(row.through) : "Unreported"}</td>
                <td className={row.state === "covered" ? "system-ok" : "system-warning"}>
                  {row.gap_days === null
                    ? "Unknown"
                    : row.gap_days
                      ? `${number(row.gap_days)}d`
                      : "Covered"}
                </td>
                <td>{number(row.revisions)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
      <p className="caption">
        A gap measures unconfirmed coverage, not lost rows. A quiet feed can be covered.
      </p>
    </div>
  );
}

function Checks({ review }: { review: Review }) {
  const c = review.checks;
  if (!c) return null;
  const s = c.signals;
  return (
    <div>
      <h3>{outcome[c.outcome]}</h3>
      <p className="caption">
        Evaluation freeze {shortDate(c.freeze)}. Signals use the coverage target.
      </p>
      <dl className="signal-counts">
        <div>
          <dt>Similar plan groups</dt>
          <dd>{number(s.similar_plan_groups)}</dd>
        </div>
        <div>
          <dt>Plans at {policy.highFee}+ simulated units a month</dt>
          <dd>{number(s.high_fee_plans)}</dd>
        </div>
        <div>
          <dt>Subscriber-days with {policy.highPayments}+ failures</dt>
          <dd>{number(s.high_payment_days)}</dd>
        </div>
      </dl>
      <p className="caption">
        Subscriber-days with repeated activity: {number(s.repeated_activity_days)}. With multiple
        payment failures: {number(s.multiple_payment_days)}. Neither proves duplication.
      </p>
      {c.limited_support && (
        <p className="signal-note">Too few rows for all monthly input comparisons.</p>
      )}
      {c.input_shift && (
        <p className="signal-note">At least one input shift reached the review threshold.</p>
      )}
      {c.count_changes && <p className="signal-note">Later records changed counts after cutoff.</p>}
      {c.outcome !== "matched" && <p className="signal-note">Input comparisons unavailable.</p>}
    </div>
  );
}

function Observation({ review, data }: { review: Review; data: SystemData }) {
  const fresh = review.freshness;
  const batch = fresh.delivery;
  return (
    <>
      <div className="delivery-action" data-action={review.action} aria-live="polite">
        <h3>
          {fresh.source_id}: {actions[review.action]}
        </h3>
        <p>{guidance[review.action]}</p>
      </div>
      <ObservationComparison data={data} review={review} />
      <dl className="schedule-facts">
        <div>
          <dt>Expected through</dt>
          <dd>{shortDate(fresh.expected_through)}</dd>
        </div>
        <div>
          <dt>Due</dt>
          <dd>{shortDate(fresh.due_on)}</dd>
        </div>
        <div>
          <dt>Received</dt>
          <dd>
            {batch ? shortDate(batch.received_on) : "No delivery"}
            {batch && batch.received_late_days > 0 && (
              <span className="system-warning"> ({number(batch.received_late_days)}d late)</span>
            )}
          </dd>
        </div>
        <div>
          <dt>Observed</dt>
          <dd>{shortDate(fresh.observed_on)}</dd>
        </div>
        <div>
          <dt>Timeliness</dt>
          <dd>
            {
              { covered: "Covered", late: "Late", overdue: "Overdue", pending: "Pending" }[
                fresh.state
              ]
            }
          </dd>
        </div>
      </dl>
      <div className="candidate-evidence">
        <FeedLedger review={review} />
        <Checks review={review} />
      </div>
      <details className="quality-refs">
        <summary>Observation references</summary>
        <p>
          Policy: <code>{review.policy_version}</code>
        </p>
        <p>
          Observation run: <code>{review.run_id}</code>
        </p>
        {batch && (
          <p>
            {review.quarantine_ref ? "Quarantine reference" : "Received release"}:{" "}
            <code>{batch.source_release_id}</code>
          </p>
        )}
        {review.checks?.receipt_sha256 && (
          <p>
            Matched receipt: <code>{review.checks.receipt_sha256}</code>
          </p>
        )}
        {review.findings.length > 0 && (
          <p>
            Reasons: <code>{review.findings.join(", ")}</code>
          </p>
        )}
      </details>
      <Handoff data={data} review={review} />
    </>
  );
}

export function QualityCenter({ data }: { data: SystemData }) {
  const [index, setIndex] = useState(0);
  const rows = data.quality_reviews;
  const active = data.active_release;
  const failed = data.runs.find((run) => run.state === "failed" && run.mode === "source-intake");
  return (
    <section
      className="panel quality-center"
      id="quality-center"
      aria-labelledby="quality-title"
      tabIndex={-1}
      ref={focusLinkedSection}
    >
      <div className="section-heading">
        <div>
          <h2 id="quality-title">Data Quality Center</h2>
          <p className="caption">
            Expected deliveries are checked separately from pipeline attempts and published scores.
          </p>
        </div>
        {rows && rows.length > 0 && (
          <label>
            Recorded observation
            <select value={index} onChange={(event) => setIndex(Number(event.target.value))}>
              {rows.map((r, i) => (
                <option key={r.run_id} value={i}>
                  {i === 0 ? "Last recorded" : `Earlier ${i}`} · {r.freshness.source_id} ·{" "}
                  {shortDate(r.freshness.observed_on)} · {r.run_id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {!rows ? (
        <p className="notice" role="alert">
          Delivery observations could not be verified. Check the local history before using this
          batch.
        </p>
      ) : rows.length ? (
        <Observation key={rows[index].run_id} data={data} review={rows[index]} />
      ) : (
        <p>
          No delivery observation recorded. Run <code>retentionops record-quality</code> to record a
          scheduled check.
        </p>
      )}
      {failed && (
        <p className="signal-note">
          {failed.error_type === "DuplicateRevisionError"
            ? "Intake rejected a repeated event revision."
            : "A recent intake failed."}{" "}
          Attempt: <code>{failed.run_id}</code>
        </p>
      )}
      <p className="caption">
        Showing up to ten recorded checks. Do not infer coverage for other dates.{" "}
        <a href="#pipeline-attempts">Pipeline history</a>
        {active && data.publication_state === "ready" && (
          <>
            {" "}
            ·{" "}
            {data.release_lineage && (
              <>
                <a href="#queue-lineage">Trace this queue</a> ·{" "}
              </>
            )}
            <Link href={`/status?model_version=${active.model_version}`}>
              Published model evidence
            </Link>
          </>
        )}
      </p>
    </section>
  );
}
