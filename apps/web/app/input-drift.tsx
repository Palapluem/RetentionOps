import Link from "next/link";
import { useState } from "react";
import { number, percent, type SystemData, shortDate, type WorkspaceData } from "../lib/data";
import { type InputDrift, reviewCount, validDrift } from "../lib/input-drift";
import { featureNames } from "./model-evidence";
import { ScrollArea } from "./scroll-area";

type Month = InputDrift["comparisons"][number];
type Shift = Month["features"][number];
const invalid = "Input comparisons do not reconcile with this release. Refresh to check again.";

export function DriftNotice({ data }: { data: SystemData }) {
  const status = data.active_release;
  const quality = data.quality_summary;
  const report = status?.input_drift;
  if (!status || report == null || !quality || data.publication_state !== "ready") return null;
  if (
    status.model_version !== quality.model_version ||
    !validDrift(status, quality.cohorts, report)
  )
    return (
      <p className="notice" role="alert">
        {invalid}
      </p>
    );
  const flagged = report.comparisons.filter(
    (m) => m.volume_review || m.features.some((f) => f.review),
  );
  if (!flagged.length) return null;
  return (
    <p className="notice input-advisory">
      Published inputs need review for {flagged.map((m) => shortDate(m.cutoff)).join(" and ")}.
      Scores remain available.{" "}
      <Link href={`/status?model_version=${encodeURIComponent(status.model_version)}#input-shifts`}>
        Compare input distributions
      </Link>
    </p>
  );
}

function bucketLabel(f: Shift, index: number) {
  if (f.feature === "auto_renew") return index ? "On" : "Off";
  const low = f.edges[index - 1];
  const next = f.edges[index];
  if (low === undefined) return next === 1 ? "0" : `< ${next}`;
  if (next === undefined) return `≥ ${low}`;
  if (f.feature === "monthly_fee") return `${low} to < ${next}`;
  return low === next - 1 ? String(low) : `${low}–${next - 1}`;
}

function Share({ count, rows }: { count: number | undefined; rows: number }) {
  if (count === undefined) return <td>Not measured</td>;
  return (
    <td>
      {percent(count / rows)}
      <small>{count === 1 ? "1 row" : `${number(count)} rows`}</small>
    </td>
  );
}

function Buckets({ report, reference }: { report: InputDrift; reference: number }) {
  const { comparisons } = report;
  const available = comparisons.find((m) => m.features.length)?.features;
  // Open on a flagged distribution first. Never substitute data for a small cohort.
  const [selected, select] = useState(() =>
    Math.max(
      0,
      available?.findIndex((_, i) => comparisons.some((m) => m.features[i]?.review)) ?? 0,
    ),
  );
  if (!available) return null;
  const shift = available[selected];
  return (
    <div className="input-buckets">
      <label>
        Compare ranges
        <select value={selected} onChange={(e) => select(e.currentTarget.selectedIndex)}>
          {available.map((f, i) => (
            <option key={f.feature} value={i}>
              {featureNames[f.feature]}
            </option>
          ))}
        </select>
      </label>
      <ScrollArea label="Input distribution by range">
        <table aria-label={`${featureNames[shift.feature]} by range`}>
          <thead>
            <tr>
              <th scope="col">Range</th>
              <th scope="col">Training</th>
              {comparisons.map((m) => (
                <th key={m.cutoff} scope="col">
                  {shortDate(m.cutoff)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shift.reference_counts.map((count, i) => {
              const label = bucketLabel(shift, i);
              return (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  <Share count={count} rows={reference} />
                  {comparisons.map((m) => (
                    <Share
                      key={m.cutoff}
                      count={m.features[selected]?.observed_counts[i]}
                      rows={m.rows}
                    />
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </ScrollArea>
    </div>
  );
}

function Volume({ month, threshold }: { month: Month; threshold: number }) {
  const delta = month.volume_change;
  const nearThreshold =
    delta !== null &&
    !month.volume_review &&
    Number((Math.abs(delta) * 100).toFixed(1)) === threshold;
  return (
    <td>
      {number(month.rows)}
      {delta !== null && (
        <small className={month.volume_review ? "system-warning" : undefined}>
          {nearThreshold
            ? delta > 0
              ? `<+${threshold}%`
              : `>−${threshold}%`
            : `${delta > 0 ? "+" : ""}${percent(delta)}`}
          {month.volume_review && " · Review"}
        </small>
      )}
    </td>
  );
}

function Distance({ shift, threshold }: { shift?: Shift; threshold: number }) {
  if (!shift) return <td>Not measured</td>;
  const rounded = shift.distance.toFixed(3);
  return (
    <td className={shift.review ? "flagged" : undefined}>
      <span className="shift-meter" aria-hidden="true">
        <span style={{ width: `${shift.distance * 100}%` }} />
        <i style={{ left: `${threshold}%` }} />
      </span>
      {!shift.review && Number(rounded) >= threshold / 100 ? `<${rounded}` : rounded}
      {shift.review && <small className="system-warning">Review</small>}
    </td>
  );
}

function Comparison({ report }: { report: InputDrift }) {
  const { reference, comparisons, review_percent: threshold, minimum_rows: minimum } = report;
  const total = reference[0].rows + reference[1].rows;
  const size = reference.every((m) => m.rows >= minimum);
  const fields = comparisons.find((m) => m.features.length)?.features;
  const count = reviewCount(report);
  const partial = comparisons.some((m) => !m.features.length);
  return (
    <>
      <div className="section-heading">
        <h2>Input shifts</h2>
        <span className={count ? "badge watch" : "subtle-label"}>
          {count
            ? `${count} ${count === 1 ? "check needs" : "checks need"} review`
            : partial
              ? "Insufficient rows"
              : "No review threshold reached"}
        </span>
      </div>
      <p className="caption">
        Training reference:{" "}
        {reference.map((m) => `${shortDate(m.cutoff)} (${number(m.rows)} rows)`).join(" and ")}.
        Monthly average: {number(total / 2)}.
      </p>
      {partial && (
        <p className="shift-support">
          {size
            ? `Volume is checked, but distributions need ${minimum} eligible rows in the comparison month.`
            : `No comparison is available. Each training month needs at least ${minimum} eligible rows.`}
        </p>
      )}
      <div className={fields ? "two-column shift-comparison" : "shift-comparison"}>
        <div>
          <ScrollArea label="Eligible rows and input distances">
            <table aria-label="Input shifts against training">
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  {comparisons.map((m) => (
                    <th scope="col" key={m.cutoff}>
                      {shortDate(m.cutoff)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <th scope="row">Eligible rows</th>
                  {comparisons.map((m) => (
                    <Volume month={m} threshold={threshold} key={m.cutoff} />
                  ))}
                </tr>
                {fields?.map((f, i) => (
                  <tr key={f.feature}>
                    <th scope="row">{featureNames[f.feature]}</th>
                    {comparisons.map((m) => (
                      <Distance key={m.cutoff} shift={m.features[i]} threshold={threshold} />
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollArea>
          {size && (
            <p className="caption">
              Review a change of {threshold}% or more from the monthly average.
              {fields &&
                ` Input distances use total variation against all ${number(total)} training rows: 0 means identical shares, 1 means no overlap. The marker shows the review threshold of ${(threshold / 100).toFixed(2)}.`}
            </p>
          )}
        </div>
        <Buckets report={report} reference={total} />
      </div>
      {count > 0 && (
        <p className="shift-support">
          Check upstream capture, plan changes and eligibility. A matching receipt cannot rule out
          missing events before export. These signals do not change the model or prove why behavior
          changed.
        </p>
      )}
    </>
  );
}

function focusLinkedSection(node: HTMLElement | null) {
  if (node && window.location.hash === "#input-shifts") node.focus();
}

export function InputShifts({ data }: { data: WorkspaceData }) {
  const { status, cohorts } = data;
  const drift = status.input_drift;
  return (
    <section
      id="input-shifts"
      ref={focusLinkedSection}
      tabIndex={-1}
      className="panel"
      aria-label="Input shifts"
    >
      {drift == null ? (
        <>
          <h2>Input shifts</h2>
          <p className="caption">
            {status.event_release_id
              ? "No input comparison was recorded for this older event release."
              : "Snapshot runs do not measure event input shifts."}
          </p>
        </>
      ) : validDrift(status, cohorts.items, drift) ? (
        <Comparison report={drift} key={status.model_version} />
      ) : (
        <p role="alert">{invalid}</p>
      )}
    </section>
  );
}
