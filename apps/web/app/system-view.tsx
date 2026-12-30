"use client";

import { CircleAlert, CircleCheck, ExternalLink } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import {
  type DataQualitySummary,
  modelNames,
  number,
  percent,
  ReviewConflict,
  readData,
  type SystemData,
  shortDate,
  timestamp,
} from "../lib/data";
import { modelPin, validReviewCurve } from "../lib/lineage";
import { verifiedReviews } from "../lib/quality";
import { digest } from "../lib/source-delivery";
import { DriftNotice } from "./input-drift";
import { RevisionNotice } from "./input-revisions";
import { InsightPanel } from "./insight-panel";
import { QualityCenter, QualityNotice } from "./quality-center";
import { QueueLineage, verifiedTrace } from "./queue-lineage";
import { ReviewCurve } from "./review-curve";
import { Frame, RunHistoryTable, UnfinishedNotice } from "./workspace";

type LoadState =
  | { kind: "loading" }
  | { kind: "conflict" }
  | { kind: "error"; message: string }
  | { kind: "ready"; data: Awaited<ReturnType<typeof readSystem>>; signal: AbortSignal };

const artifactLabels: Record<SystemData["model_artifact_state"], string> = {
  not_published: "Awaiting publication",
  verified: "Checksum verified",
  missing: "Artifact missing",
  mismatch: "Checksum mismatch",
  unavailable: "Could not verify",
};

function CohortEvidence({ quality }: { quality: DataQualitySummary }) {
  return (
    <section className="cohort-ledger" aria-labelledby="cohort-title">
      <div className="section-heading">
        <h2 id="cohort-title">Cohort outcomes</h2>
        <Link href="/cohorts" className="text-link">
          Compare cohorts
        </Link>
      </div>
      <section
        id="cohort-evidence"
        className="table-scroll"
        aria-label="Mature cohort denominators table"
        // biome-ignore lint/a11y/noNoninteractiveTabindex: Scrollable evidence must accept keyboard focus.
        tabIndex={0}
      >
        <table aria-label="Mature cohort denominators" className="cohort-table">
          <thead>
            <tr>
              <th scope="col">Cutoff</th>
              <th scope="col">Partition</th>
              <th scope="col">Eligible</th>
              <th scope="col">Churned</th>
              <th scope="col">Churn rate</th>
            </tr>
          </thead>
          <tbody>
            {quality.cohorts.map((cohort) => (
              <tr
                key={cohort.as_of_date}
                className={cohort.partition === "test" ? "test-row" : undefined}
              >
                <th scope="row">
                  {shortDate(cohort.as_of_date)}
                  <small className="mobile-partition">{cohort.partition}</small>
                </th>
                <td>{cohort.partition}</td>
                <td>{number(cohort.eligible)}</td>
                <td>{number(cohort.churned)}</td>
                <td>{percent(cohort.churn_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </section>
  );
}

function Quality({ quality, empty }: { quality: DataQualitySummary | null; empty: boolean }) {
  const rows = quality
    ? [
        { name: "Validation", value: quality.validation_average_precision },
        { name: "Test", value: quality.test_average_precision },
        { name: "Test prior", value: quality.baseline_average_precision },
      ]
    : [];
  return (
    <section className="panel" aria-labelledby="data-quality-heading">
      <div className="section-heading">
        <h2 id="data-quality-heading">Data quality & model health</h2>
        <span className="subtle-label">
          {quality
            ? `Label freeze ${shortDate(quality.evaluation_freeze)}`
            : empty
              ? "Awaiting first publication"
              : "Verification failed"}
        </span>
      </div>
      {quality ? (
        <div className="quality-metrics">
          <section
            id="model-evidence"
            className="precision-comparison"
            aria-label="Average precision comparison"
            tabIndex={-1}
          >
            <h3>Average precision</h3>
            <dl>
              {rows.map(({ name, value }) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>
                    {value !== null && (
                      <span className="precision-track" aria-hidden="true">
                        <span className="precision-fill" style={{ width: `${value * 100}%` }} />
                      </span>
                    )}
                    {value?.toFixed(3) ?? "N/A"}
                  </dd>
                </div>
              ))}
            </dl>
            <p className="caption">
              Validation selects the model. Test compares it with a constant prior on a 0–1 scale.
            </p>
          </section>
          <dl className="quality-list">
            <div>
              <dt>Test Brier score</dt>
              <dd>
                {quality.test_brier.toFixed(3)}
                <small>Mean squared probability error, lower is better</small>
              </dd>
            </div>
            <div>
              <dt>Top 10% of scores</dt>
              <dd>
                {percent(quality.recall_at_10pct)} recall
                <small>
                  {number(quality.captured_churners)} of {number(quality.test_churned)} churners
                </small>
              </dd>
            </div>
            <div>
              <dt>Top 10% of scores</dt>
              <dd>
                {percent(quality.precision_at_10pct)} precision
                <small>
                  {number(quality.captured_churners)} of {number(quality.review_capacity)} selected
                </small>
              </dd>
            </div>
          </dl>
        </div>
      ) : (
        <p className="caption">
          {empty
            ? "Publish a release to inspect its metrics."
            : "Metrics are hidden until verification succeeds."}
        </p>
      )}
    </section>
  );
}

function ReleaseEvidence({ data }: { data: SystemData }) {
  const active = data.active_release;
  const quality = data.quality_summary;
  if (!active || !quality || data.publication_state !== "ready") return null;
  const stages = [
    ["Source", active.event_release_id ? "Synthetic events" : "Synthetic snapshots"],
    ["Features", `${active.features.length} approved inputs`],
    ["Model", modelNames[active.model_family]],
    ["Scores", `${number(quality.scored_rows)} rows reconciled`],
    ["Read API", "Responding"],
  ];
  return (
    <section className="panel" id="release-evidence" tabIndex={-1} aria-label="Local system state">
      <div className="section-heading">
        <h2>The active release is serving</h2>
        <Link className="text-link" href="/status">
          Inspect data & model <ExternalLink size={14} aria-hidden="true" />
        </Link>
      </div>
      <ol className="system-flow" aria-label="Local pipeline stages">
        {stages.map(([name, value]) => (
          <li key={name}>
            <span>{name}</span>
            <div>{value}</div>
          </li>
        ))}
      </ol>
      <div className="two-column system-lineage">
        <div>
          <h3>Active release</h3>
          <dl className="lineage">
            <dt>Checked</dt>
            <dd>{timestamp(data.observed_at)}</dd>
            <dt>Selected candidate</dt>
            <dd>{active.selected_candidate}</dd>
            <dt>Score & feature integrity</dt>
            <dd className={active.publication_sha256 ? "system-ok" : "system-warning"}>
              {active.publication_sha256
                ? "Content verified"
                : "Legacy checks only. Rebuild before restore."}
            </dd>
            <dt>Model artifact</dt>
            <dd
              className={data.model_artifact_state === "verified" ? "system-ok" : "system-warning"}
            >
              {artifactLabels[data.model_artifact_state]}
            </dd>
            <dt>Model version</dt>
            <dd>
              <code>{active.model_version}</code>
            </dd>
          </dl>
          <details className="hash-details">
            <summary>Source & artifact evidence</summary>
            <dl className="lineage">
              <dt>Source release</dt>
              <dd>
                <code>{active.source_release_id}</code>
              </dd>
              <dt>Event release</dt>
              <dd>
                <code>{active.event_release_id || "Snapshot source"}</code>
              </dd>
              <dt>Dataset SHA-256</dt>
              <dd>
                <code>{active.dataset_sha256}</code>
              </dd>
              {active.publication_sha256 && (
                <>
                  <dt>Publication SHA-256</dt>
                  <dd>
                    <code>{active.publication_sha256}</code>
                  </dd>
                </>
              )}
              <dt>Model SHA-256</dt>
              <dd>
                <code>{active.model_sha256}</code>
              </dd>
            </dl>
          </details>
        </div>
        <section id="source-evidence" tabIndex={-1}>
          <h3>Simulated labels</h3>
          <p>{data.source_truth.label_definition}</p>
          <dl className="lineage">
            <dt>Source coverage</dt>
            <dd>
              {active.source_complete_through
                ? shortDate(active.source_complete_through)
                : "Watermark not declared"}
            </dd>
            <dt>Input rows</dt>
            <dd>
              {number(quality.source_rows)}{" "}
              {quality.source_kind === "event_derived" ? "event revisions" : "snapshots"}
            </dd>
            <dt>Eligible features</dt>
            <dd>{number(quality.feature_rows)}</dd>
            <dt>Excluded</dt>
            <dd>
              {quality.excluded_rows === null
                ? "Not recorded for snapshots"
                : number(quality.excluded_rows)}
            </dd>
            <dt>Label maturity</dt>
            <dd>{quality.label_maturity_status}</dd>
            <dt>External data</dt>
            <dd>No approved source connected</dd>
          </dl>
        </section>
      </div>
    </section>
  );
}

export default function SystemView() {
  return (
    <Suspense fallback={<p role="status">Loading system status…</p>}>
      <SystemRoute />
    </Suspense>
  );
}

function SystemRoute() {
  const [revision, setRevision] = useState(0);
  const query = useSearchParams();
  const pins = query.getAll("quality_run");
  const pin = pins.length > 1 ? "" : pins[0];
  const models = query.getAll("model_version");
  const depths = query.getAll("depth");
  const badDepth =
    depths.length > 1 || (depths.length === 1 && !/^(?:[1-9]?5|[1-9]0|100)$/.test(depths[0]));
  const model = models.length && (badDepth || models.length !== 1) ? "" : models[0];
  return (
    <SystemContent
      key={JSON.stringify([revision, pin, model])}
      pin={pin}
      model={model}
      refresh={() => setRevision((value) => value + 1)}
    />
  );
}

async function readSystem(pin: string | undefined, model: string | undefined, signal: AbortSignal) {
  if ((pin !== undefined && !digest(pin)) || (model !== undefined && !modelPin(model)))
    throw new ReviewConflict();
  const query = new URLSearchParams();
  if (model) query.set("model_version", model);
  if (pin) query.set("quality_run", pin);
  const data = await readData<SystemData>(
    query.size ? `system-status?${query}` : "system-status",
    signal,
  );
  const reviews = await verifiedReviews(data.quality_reviews);
  const curveValid = validReviewCurve(data);
  const trace = curveValid ? verifiedTrace(data) : null;
  if (
    (pin && pin !== reviews?.[0]?.run_id) ||
    (model &&
      (data.publication_state !== "ready" ||
        data.active_release?.model_version !== model ||
        !curveValid ||
        ((data.active_release.input_revisions != null || data.release_lineage != null) && !trace)))
  )
    throw new ReviewConflict();
  return { ...data, curveValid, release_lineage: trace, quality_reviews: reviews };
}

type SystemProps = { refresh: () => void; pin: string | undefined; model: string | undefined };
function SystemContent({ refresh, pin, model }: SystemProps) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  useEffect(() => {
    const controller = new AbortController();
    readSystem(pin, model, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted)
          setState({ kind: "ready", data, signal: controller.signal });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (error instanceof ReviewConflict) setState({ kind: "conflict" });
        else
          setState({
            kind: "error",
            message:
              error instanceof Error ? error.message : "Retry after the data service recovers.",
          });
      });
    return () => controller.abort();
  }, [pin, model]);
  if (state.kind === "conflict")
    return (
      <Frame view="system" refresh={refresh}>
        <section className="panel error-state" role="alert">
          {model !== undefined ? (
            <>
              <h2>Check the queue handoff</h2>
              <p>
                The release, observation or review size cannot be confirmed. Check the current
                evidence before sharing another queue.
              </p>
              <a className="text-link" href="/#queue-lineage">
                Open current System
              </a>
            </>
          ) : (
            <>
              <h2>Check the delivery observation</h2>
              <p>
                This link no longer identifies the last verified check. Open the latest observations
                before deciding.
              </p>
              <a className="text-link" href="/#quality-center">
                Open Data Quality Center
              </a>
            </>
          )}
        </section>
      </Frame>
    );
  if (state.kind === "loading")
    return (
      <Frame view="system" refresh={refresh}>
        <section className="panel loading-state" role="status">
          Loading system status…
        </section>
      </Frame>
    );
  if (state.kind === "error")
    return (
      <Frame view="system" refresh={refresh}>
        <section className="panel error-state" role="alert">
          <h2>System status could not be loaded</h2>
          <p>{state.message}</p>
          <button type="button" className="button primary" onClick={refresh}>
            Retry
          </button>
        </section>
      </Frame>
    );

  const { data, signal } = state;
  const empty = data.publication_state === "empty";
  const quality = data.publication_state === "ready" ? data.quality_summary : null;
  const latest = data.runs[0];
  const embargo = latest?.state === "failed" && latest.error_type === "LabelEmbargoError";
  const sourceMismatch = latest?.error_type === "SourceDeliveryMismatch";
  const mismatch =
    latest?.state === "failed" &&
    (sourceMismatch || latest.error_type === "ActivityDeliveryMismatch");
  const verified =
    data.model_artifact_state === "verified" && data.active_release?.publication_sha256;
  return (
    <Frame
      view="system"
      refresh={refresh}
      cutoff={quality?.score_cutoff}
      context={
        quality && (
          <a
            className={verified ? "health-link" : "health-link system-warning"}
            href="#release-evidence"
          >
            {verified ? (
              <CircleCheck size={16} aria-hidden="true" />
            ) : (
              <CircleAlert size={16} aria-hidden="true" />
            )}
            {verified ? "Verified release" : "Check release"}
          </a>
        )
      }
    >
      {!quality && (
        <section className="state-panel" aria-label="Local system state">
          <h2>
            {!empty
              ? "Check the active publication"
              : data.unfinished
                ? "Check the pipeline before publishing"
                : embargo
                  ? "Check label timing before publishing"
                  : mismatch
                    ? "Check the delivery before publishing"
                    : "Publish the first local release"}
          </h2>
          <p>{empty ? "No active scored source" : data.message}</p>
          {empty && data.unfinished ? (
            <p>Confirm the previous process has stopped before starting another pipeline.</p>
          ) : empty && embargo ? (
            <p>Review when each renewal correction became available before replaying the source.</p>
          ) : empty && mismatch ? (
            <p>Keep the original producer receipt. Check the received source before replaying.</p>
          ) : (
            <p>
              {empty
                ? "From the demo root, run "
                : "Keep the current data root. Inspect candidates with "}
              <code>{empty ? "retentionops events" : "retentionops releases"}</code>, then refresh.
            </p>
          )}
          <a className="text-link" href="#pipeline-attempts">
            View attempts
          </a>
        </section>
      )}
      {latest?.state === "failed" && (
        <p className="notice" role="alert">
          {quality
            ? "The latest attempt failed. The previous successful release remains active."
            : "The latest attempt failed. Check the pipeline history before retrying."}{" "}
          {embargo && "A label missed its monthly deadline. "}
          {mismatch && (
            <>
              {sourceMismatch
                ? "Source delivery did not match the producer receipt."
                : "Activity delivery did not match the producer receipt."}{" "}
              Check the original export and receipt before retrying.{" "}
            </>
          )}
          {quality && <a href="#pipeline-attempts">View attempts</a>}
        </p>
      )}
      <UnfinishedNotice attempts={data.unfinished} />
      {quality && data.model_artifact_state !== "verified" && (
        <p className="notice">
          {artifactLabels[data.model_artifact_state]}. Scores remain readable. Check the model files
          before restoring this release.
        </p>
      )}
      <QualityNotice data={data} />
      <DriftNotice data={data} />
      <RevisionNotice data={data} />
      {quality &&
        (data.curveValid ? (
          <ReviewCurve quality={quality} />
        ) : (
          <p className="notice" role="alert">
            Review counts could not be verified. Refresh before opening the ranked queue.
          </p>
        ))}
      <div className={quality ? "analysis-row" : "panel"}>
        {quality && <CohortEvidence quality={quality} />}
        <InsightPanel quality={quality} signal={signal} refresh={refresh} />
      </div>
      <Quality quality={quality} empty={empty} />
      {quality && <QueueLineage data={data} />}
      <QualityCenter data={data} />
      <ReleaseEvidence data={data} />
      <section className="panel" id="pipeline-attempts" tabIndex={-1}>
        <div className="section-heading">
          <h2>Pipeline attempts</h2>
          <span className="subtle-label">Last 10 recorded stages</span>
        </div>
        <RunHistoryTable
          runs={data.runs}
          label="System pipeline attempts"
          emptyMessage={
            empty
              ? "No pipeline attempt is recorded. Run the synthetic pipeline to begin."
              : "No pipeline history is available."
          }
        />
        <p className="caption">
          Source rows count event revisions. Model rows count scored subscribers.
        </p>
      </section>
      <section className="panel infrastructure">
        <h2>Local environment</h2>
        <dl className="infrastructure-list">
          <div>
            <dt>Score store</dt>
            <dd>{data.infrastructure.score_store}, read-only API</dd>
          </div>
          <div>
            <dt>Google Cloud</dt>
            <dd>Not connected</dd>
          </div>
          <div>
            <dt>API authentication</dt>
            <dd>Not configured</dd>
          </div>
        </dl>
      </section>
    </Frame>
  );
}
