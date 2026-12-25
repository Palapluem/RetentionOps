"use client";

import Link from "next/link";
import { type ReactNode, useEffect, useState } from "react";
import {
  type DataQualitySummary,
  number,
  percent,
  readData,
  type SystemData,
  shortDate,
  timestamp,
} from "../lib/data";
import { InsightPanel } from "./insight-panel";
import { Frame, RunHistoryTable } from "./workspace";

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; data: SystemData; signal: AbortSignal };

function PrecisionComparison({ quality }: { quality: DataQualitySummary }) {
  const rows = [
    { name: "Validation", value: quality.validation_average_precision },
    { name: "Test", value: quality.test_average_precision },
    { name: "Test prior", value: quality.baseline_average_precision },
  ];
  return (
    <section
      id="model-evidence"
      className="precision-comparison"
      aria-label="Average precision comparison"
      tabIndex={-1}
    >
      <div>
        <h3>Average precision</h3>
        <p className="caption">
          Validation guides model selection. Test compares the frozen model with a constant prior.
          Scale: 0 to 1.
        </p>
      </div>
      <dl>
        {rows.map(({ name, value }) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>
              <span aria-hidden="true">
                <span style={{ width: `${(value ?? 0) * 100}%` }} />
              </span>
              {value?.toFixed(3) ?? "N/A"}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

const artifactLabels: Record<SystemData["model_artifact_state"], string> = {
  not_published: "Awaiting publication",
  verified: "Checksum verified",
  missing: "Artifact missing",
  mismatch: "Checksum mismatch",
  unavailable: "Could not verify",
};

function ScrollableTable({ children }: { children: ReactNode }) {
  return (
    <section
      id="cohort-evidence"
      className="table-scroll"
      aria-label="Mature cohort denominators table"
      // biome-ignore lint/a11y/noNoninteractiveTabindex: Keyboard users need to scroll the table.
      tabIndex={0}
    >
      {children}
    </section>
  );
}

export default function SystemView() {
  const [revision, setRevision] = useState(0);
  return <SystemContent key={revision} refresh={() => setRevision((value) => value + 1)} />;
}

function SystemContent({ refresh }: { refresh: () => void }) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    readData<SystemData>("system-status", controller.signal)
      .then((data) => {
        if (!controller.signal.aborted)
          setState({ kind: "ready", data, signal: controller.signal });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setState({
            kind: "error",
            message:
              error instanceof Error ? error.message : "Retry after the data service recovers.",
          });
      });
    return () => controller.abort();
  }, []);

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
  const ready = data.publication_state === "ready";
  const empty = data.publication_state === "empty";
  const active = ready ? data.active_release : null;
  const quality = ready ? data.quality_summary : null;
  const latest = data.runs[0];
  const attention =
    ready && (data.model_artifact_state !== "verified" || latest?.state === "failed");
  const stageValue = empty ? "Awaiting publication" : "Could not verify";
  const stages = [
    {
      name: "Source",
      value: active
        ? active.event_release_id
          ? "Synthetic events"
          : "Synthetic snapshots"
        : stageValue,
    },
    { name: "Features", value: active ? `${active.features.length} approved inputs` : stageValue },
    {
      name: "Selected model",
      value: active
        ? active.model_family === "lightgbm"
          ? "LightGBM"
          : "Logistic Regression"
        : stageValue,
    },
    {
      name: "Scores",
      value: ready ? `${number(data.scored_customers ?? 0)} rows reconciled` : stageValue,
    },
    { name: "Read API", value: "Responding" },
  ];

  return (
    <Frame view="system" refresh={refresh} cutoff={quality?.score_cutoff}>
      <div className="panel system-briefing">
        <section className="system-summary" aria-label="Local system state">
          <div className="briefing-heading">
            <span className={`badge ${ready && !attention ? "low" : empty ? "neutral" : "watch"}`}>
              {attention
                ? "Attention"
                : ready
                  ? "Serving"
                  : empty
                    ? "Awaiting first publication"
                    : "Unavailable"}
            </span>
            <span className="caption">Checked {timestamp(data.observed_at)}</span>
          </div>
          <h2>
            {ready
              ? "The active release is serving"
              : empty
                ? "Publish the first local release"
                : "Check the active publication"}
          </h2>
          <p>
            {active && quality
              ? `${number(quality.scored_rows)} scored subscribers · ${active.model_family === "lightgbm" ? "LightGBM" : "Logistic Regression"} · Release …${active.model_version.slice(-10)}`
              : data.message}
          </p>
          {ready && data.model_artifact_state !== "verified" && (
            <p className="system-notice">
              {artifactLabels[data.model_artifact_state]}. Scores remain readable. Check the model
              files before restoring this release.
            </p>
          )}
          {!ready && (
            <p className="operator-hint">
              {empty
                ? "From the demo root, run "
                : "Preserve the data root. Inspect restore candidates with "}
              <code>{empty ? "retentionops events" : "retentionops releases"}</code>, then refresh.
            </p>
          )}
          {latest?.state === "failed" && (ready || empty) && (
            <p className="system-notice">
              {ready
                ? "The latest attempt failed. The previous successful release remains active."
                : "The latest attempt failed. Check the pipeline history below before retrying."}
            </p>
          )}
          <div className="briefing-actions">
            {ready && (
              <a className="text-link" href="#release-evidence">
                Check release
              </a>
            )}
            <a className="text-link" href="#pipeline-attempts">
              View attempts
            </a>
          </div>
        </section>
        <InsightPanel quality={quality} signal={signal} refresh={refresh} />
      </div>

      <ol className="system-flow" aria-label="Local pipeline stages">
        {stages.map((stage, index) => (
          <li key={stage.name} className={ready || index === 4 ? "stage-ready" : "stage-waiting"}>
            <span className="stage-dot" aria-hidden="true" />
            <h2>{stage.name}</h2>
            <p>{stage.value}</p>
          </li>
        ))}
      </ol>

      <div className="two-column system-lineage">
        <section className="panel" id="release-evidence" tabIndex={-1}>
          <div className="section-heading">
            <h2>Active release</h2>
            {active && (
              <Link className="text-link" href="/status">
                Inspect data & model
              </Link>
            )}
          </div>
          {active ? (
            <dl className="lineage">
              <dt>Selected estimator</dt>
              <dd>{active.model_family === "lightgbm" ? "LightGBM" : "Logistic Regression"}</dd>
              <dt>Candidate</dt>
              <dd>{active.selected_candidate}</dd>
              <dt>Validation AP</dt>
              <dd>{active.validation_average_precision?.toFixed(3) ?? "Legacy fixed baseline"}</dd>
              <dt>Scored rows</dt>
              <dd>{number(data.scored_customers ?? 0)}</dd>
              <dt>Historical cutoff</dt>
              <dd>{data.score_cutoff ? shortDate(data.score_cutoff) : "Unavailable"}</dd>
              <dt>Score & feature integrity</dt>
              <dd className={active.publication_sha256 ? "system-ok" : "system-warning"}>
                {active.publication_sha256
                  ? "Content verified"
                  : "Legacy checks only · rebuild before restore"}
              </dd>
              <dt>Model artifact</dt>
              <dd
                className={
                  data.model_artifact_state === "verified" ? "system-ok" : "system-warning"
                }
              >
                {artifactLabels[data.model_artifact_state]}
              </dd>
              <dt>Model version</dt>
              <dd>
                <code>{active.model_version}</code>
              </dd>
            </dl>
          ) : (
            <p className="empty-state">
              {empty
                ? "No successful release is published yet. Complete a synthetic pipeline run, then refresh this view."
                : "Release details cannot be trusted until the publication is repaired. Pipeline attempts below may help identify the failure."}
            </p>
          )}
          {active && (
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
          )}
        </section>
        <section className="panel source-truth" id="source-evidence" tabIndex={-1}>
          <div className="section-heading">
            <h2>Source ground truth</h2>
            <span className="badge synthetic">Simulated labels</span>
          </div>
          <p>{data.source_truth.label_definition}</p>
          <dl className="lineage">
            <dt>Scored source</dt>
            <dd>
              {active
                ? "Project-generated synthetic records"
                : empty
                  ? "No active scored source"
                  : "Could not verify"}
            </dd>
            <dt>External data</dt>
            <dd>No approved external source connected</dd>
            <dt>Source coverage</dt>
            <dd>
              {active?.source_complete_through
                ? shortDate(active.source_complete_through)
                : active
                  ? "Watermark not declared"
                  : stageValue}
            </dd>
          </dl>
          <p className="caption">
            Real-data use requires approved source rights, eligibility and outcome definitions.
          </p>
        </section>
      </div>

      <section className="panel" aria-labelledby="data-quality-heading">
        <div className="section-heading">
          <div>
            <h2 id="data-quality-heading">Data quality & model health</h2>
            {quality && (
              <p className="caption">Checks and metrics from the active synthetic release.</p>
            )}
          </div>
          <span className={`badge ${quality ? "low" : empty ? "neutral" : "watch"}`}>
            {quality ? "Release reconciled" : empty ? "No active release" : "Verification failed"}
          </span>
        </div>
        {quality ? (
          <>
            <PrecisionComparison quality={quality} />
            <dl className="quality-metrics">
              <div>
                <dt>Source path</dt>
                <dd>{quality.source_kind === "event_derived" ? "Event-derived" : "Snapshots"}</dd>
                <dd className="quality-detail">
                  {number(quality.source_rows)}{" "}
                  {quality.source_kind === "event_derived" ? "event revisions" : "snapshot rows"}
                </dd>
              </div>
              <div>
                <dt>Feature rows</dt>
                <dd>{number(quality.feature_rows)}</dd>
                <dd className="quality-detail">
                  {quality.excluded_rows === null
                    ? "No exclusion counter on the snapshot path"
                    : `${number(quality.eligible_rows)} eligible · ${number(quality.excluded_rows)} excluded`}
                </dd>
              </div>
              <div>
                <dt>Completeness</dt>
                <dd>
                  {quality.source_coverage_status === "verified" && quality.source_complete_through
                    ? `Through ${shortDate(quality.source_complete_through)}`
                    : "Watermark not declared"}
                </dd>
                <dd className="quality-detail">
                  {quality.source_coverage_status === "verified" && quality.source_complete_through
                    ? `Evaluation freeze ${shortDate(quality.evaluation_freeze)}`
                    : `Label maturity verified at ${shortDate(quality.evaluation_freeze)}`}
                </dd>
              </div>
              <div>
                <dt>Observed test churn</dt>
                <dd>{percent(quality.test_churn_rate)}</dd>
                <dd className="quality-detail">
                  {number(quality.test_churned)} of {number(quality.test_cohort_rows)} eligible
                  subscribers
                </dd>
              </div>
              <div>
                <dt>Test Brier score</dt>
                <dd>{quality.test_brier.toFixed(3)}</dd>
                <dd className="quality-detail">Mean squared probability error · lower is better</dd>
              </div>
              <div>
                <dt>Top 10% of test scores</dt>
                <dd>{percent(quality.recall_at_10pct)} recall</dd>
                <dd className="quality-detail">
                  {number(quality.captured_churners)} of {number(quality.test_churned)} churners
                </dd>
                <dd>{percent(quality.precision_at_10pct)} precision</dd>
                <dd className="quality-detail">
                  {number(quality.captured_churners)} of {number(quality.review_capacity)} selected
                </dd>
              </div>
            </dl>
            <ScrollableTable>
              <table aria-label="Mature cohort denominators">
                <thead>
                  <tr>
                    <th scope="col">Cutoff</th>
                    <th scope="col">Partition</th>
                    <th scope="col">Eligible</th>
                    <th scope="col">Mature churned</th>
                    <th scope="col">Observed churn</th>
                  </tr>
                </thead>
                <tbody>
                  {quality.cohorts.map((cohort) => (
                    <tr key={`${cohort.as_of_date}-${cohort.partition}`}>
                      <td>{shortDate(cohort.as_of_date)}</td>
                      <td>{cohort.partition}</td>
                      <td>{number(cohort.eligible)}</td>
                      <td>{number(cohort.churned)}</td>
                      <td>{percent(cohort.churn_rate)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollableTable>
            <p className="caption quality-footnote">
              {number(quality.scored_rows)} selected-model test scores reconciled to the active
              release; label maturity {quality.label_maturity_status}.{" "}
              {quality.source_kind === "snapshot"
                ? "The snapshot path does not declare an event completeness watermark."
                : "The event path verifies that source completeness covers the evaluation freeze."}{" "}
              Metrics describe historical synthetic data, not live outcomes.
            </p>
          </>
        ) : (
          <p className="empty-state">
            {empty
              ? "Quality and model checks appear after the first valid local publication."
              : "Metrics are hidden until the publication passes verification."}
          </p>
        )}
      </section>

      <section className="panel" id="pipeline-attempts" tabIndex={-1}>
        <div className="section-heading">
          <h2>Pipeline attempts</h2>
          <span className="subtle-label">Latest 10 recorded stage attempts</span>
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
          Source stages count event revisions; model stages count scored customers. Attempt state is
          the last recorded transition.
        </p>
      </section>
      <section className="panel">
        <div className="section-heading">
          <h2>Infrastructure readiness</h2>
          <span className="badge neutral">Local</span>
        </div>
        <dl className="infrastructure-list">
          <div>
            <dt>Score store</dt>
            <dd>
              {data.infrastructure.score_store}
              <small>Read-only API access</small>
            </dd>
          </div>
          <div>
            <dt>Google Cloud</dt>
            <dd>
              Not connected<small>Account, region, budget and IAM review pending</small>
            </dd>
          </div>
          <div>
            <dt>API authentication</dt>
            <dd>
              Not configured<small>Local loopback demo scope</small>
            </dd>
          </div>
        </dl>
      </section>
    </Frame>
  );
}
