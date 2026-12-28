import Link from "next/link";
import { useState } from "react";
import { number, type SystemData, shortDate, type WorkspaceData } from "../lib/data";
import { type Revisions, validRevisions } from "../lib/input-revisions";
import { focusLinkedSection, ScrollArea } from "./scroll-area";

const invalid = "Later counts do not reconcile with this release. Refresh to check again.";

export function RevisionNotice({ data }: { data: SystemData }) {
  const status = data.active_release;
  const report = status?.input_revisions;
  const quality = data.quality_summary;
  if (!status || report == null || !quality || data.publication_state !== "ready") return null;
  if (
    status.model_version !== quality.model_version ||
    report.freeze !== quality.evaluation_freeze ||
    !validRevisions(status, quality.cohorts, report)
  )
    return (
      <p className="notice" role="alert">
        {invalid}
      </p>
    );
  const dates = report.cutoffs.filter((m) => m.changed_rows).map((m) => shortDate(m.cutoff));
  if (!dates.length) return null;
  return (
    <p className="notice input-advisory">
      Later records changed individual input counts for {dates.join(", ")}. Scores still use the
      original counts.{" "}
      <Link
        href={`/status?model_version=${encodeURIComponent(status.model_version)}#input-revisions`}
      >
        Review changes after cutoff
      </Link>
    </p>
  );
}

function Direction({ units, rows, sign }: { units: number; rows: number; sign: string }) {
  return (
    <td>
      {units > 0 ? `${sign}${number(units)}` : "0"}
      <small>{rows === 1 ? "1 row" : `${number(rows)} rows`}</small>
    </td>
  );
}

function MonthLedger({ report }: { report: Revisions }) {
  const { cutoffs } = report;
  const [index, setIndex] = useState(() => {
    const latest = cutoffs.findLastIndex((m) => m.changed_rows > 0);
    return latest < 0 ? cutoffs.length - 1 : latest;
  });
  const month = cutoffs[index];
  const a = month.active_days_30d;
  const p = month.payment_failures_90d;
  const equal = a.at_cutoff === a.at_freeze && p.at_cutoff === p.at_freeze;
  return (
    <div className="revision-ledger">
      <div>
        <div className="revision-labels">
          <span>Cutoff</span>
          <span>Rows changed</span>
        </div>
        {cutoffs.map((m, i) => (
          <button
            key={m.cutoff}
            type="button"
            aria-pressed={i === index}
            aria-controls="revision-counts"
            onClick={() => setIndex(i)}
          >
            <span>{shortDate(m.cutoff)}</span>
            <span>
              {number(m.changed_rows)} of {number(m.eligible)}
            </span>
          </button>
        ))}
        <p className="caption">A row counts once even if both inputs changed.</p>
      </div>
      <div id="revision-counts">
        <ScrollArea label="Counts by knowledge date">
          <table aria-label={`Counts for ${shortDate(month.cutoff)}`}>
            <thead>
              <tr>
                <th scope="col">{shortDate(month.cutoff)}</th>
                <th scope="col">
                  Active days<small>30 days</small>
                </th>
                <th scope="col">
                  Failed payments<small>90 days</small>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr className="used-counts">
                <th scope="row">
                  At cutoff<small>Used by model</small>
                </th>
                <td>{number(a.at_cutoff)}</td>
                <td>{number(p.at_cutoff)}</td>
              </tr>
              <tr>
                <th scope="row">At freeze</th>
                <td>{number(a.at_freeze)}</td>
                <td>{number(p.at_freeze)}</td>
              </tr>
              <tr>
                <th scope="row">Increases</th>
                <Direction units={a.added} rows={a.higher_rows} sign="+" />
                <Direction units={p.added} rows={p.higher_rows} sign="+" />
              </tr>
              <tr>
                <th scope="row">Decreases</th>
                <Direction units={a.removed} rows={a.lower_rows} sign="−" />
                <Direction units={p.removed} rows={p.lower_rows} sign="−" />
              </tr>
            </tbody>
          </table>
        </ScrollArea>
        <p className="caption" aria-live="polite">
          {shortDate(month.cutoff)}:{" "}
          {month.changed_rows === 0
            ? "no individual count changed."
            : equal
              ? "the totals stayed the same because individual changes cancelled out."
              : "increases and decreases sum each subscriber’s change in days or payments."}
        </p>
      </div>
    </div>
  );
}

export function InputRevisions({ data }: { data: WorkspaceData }) {
  const { status, cohorts } = data;
  const report = status.input_revisions;
  if (!status.event_release_id && report == null) return null;
  const valid =
    report != null &&
    report.freeze === cohorts.label_freeze &&
    validRevisions(status, cohorts.items, report);
  return (
    <section
      id="input-revisions"
      ref={focusLinkedSection}
      tabIndex={-1}
      className="panel"
      aria-label="Changes after cutoff"
    >
      <div className="section-heading">
        <h2>Changes after cutoff</h2>
        {valid && <span className="subtle-label">Freeze {shortDate(report.freeze)}</span>}
      </div>
      {report == null ? (
        <p className="caption">This older release has no comparison with later records.</p>
      ) : !valid ? (
        <p role="alert">{invalid}</p>
      ) : report.cutoffs.some((m) => m.changed_rows) ? (
        <>
          <p className="caption">
            Later arrivals and corrections can change counts for the same subscribers, plans and
            windows. They never replace the inputs used for scoring.
          </p>
          <MonthLedger report={report} key={status.model_version} />
          <p className="caption">
            Check recording delays and corrections at the source. This comparison cannot detect
            events that were never recorded.
          </p>
        </>
      ) : (
        <details key={status.model_version}>
          <summary>No individual count changed across the four cutoffs. Compare totals</summary>
          <MonthLedger report={report} />
          <p className="caption">
            Only activity and payment counts are compared. Unchanged counts do not prove that every
            event was recorded.
          </p>
        </details>
      )}
    </section>
  );
}
