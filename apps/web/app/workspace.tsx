"use client";

import {
  CalendarDays,
  ChartNoAxesCombined,
  ChevronLeft,
  ChevronRight,
  Database,
  FlaskConical,
  Layers,
  LayoutDashboard,
  RefreshCw,
  Users,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  type Customer,
  type JobPage,
  modelNames,
  number,
  percent,
  ReviewConflict,
  type Risk,
  readData,
  shortDate,
  timestamp,
  type WorkspaceData,
} from "../lib/data";
import { ReplayDifferences, SourceCheck } from "./activity-delivery";
import { Campaign } from "./campaign";
import { InputShifts } from "./input-drift";
import { InputRevisions } from "./input-revisions";
import { featureNames, ModelEvidence, matchesExplanation, ScoreEvidence } from "./model-evidence";
import { ScrollArea } from "./scroll-area";

export type View = "system" | "overview" | "risk" | "cohorts" | "status";
const views = [
  { id: "system", label: "System dashboard", short: "System", icon: LayoutDashboard },
  { id: "overview", label: "Overview", short: "Overview", icon: ChartNoAxesCombined },
  { id: "risk", label: "Risk explorer", short: "Risk", icon: Users },
  { id: "cohorts", label: "Cohorts", short: "Cohorts", icon: Layers },
  { id: "status", label: "Data & model", short: "Model", icon: Database },
] as const;
const bandName = { high: "High", watch: "Watch", low: "Lower" };
const runNames: Record<string, string> = {
  events: "Event pipeline",
  snapshots: "Snapshot pipeline",
  "event-source": "Source replay",
  "source-generation": "Source generation",
  "source-intake": "Source intake",
  "restore-release": "Release restore",
};
type Filters = { search: string; band: string; auto: string; top?: string; version?: string };
const emptyFilters: Filters = { search: "", band: "all", auto: "all" };
const pageSize = 12;
const riskKeys = ["top_pct", "model_version", "band", "auto_renew", "page", "search"];

function riskLocation(params: { get: (name: string) => string | null }) {
  const search = params.get("search")?.trim() || "";
  const band = params.get("band");
  const auto = params.get("auto_renew");
  const requestedPage = Number(params.get("page") || "1");
  const page =
    Number.isSafeInteger(requestedPage) &&
    requestedPage >= 1 &&
    requestedPage <= Math.floor(100000 / pageSize) + 1
      ? requestedPage
      : 1;
  return {
    filters: {
      top: params.get("top_pct") ?? undefined,
      version: params.get("model_version") ?? undefined,
      search: /^[A-Za-z0-9-]{0,32}$/.test(search) ? search : "",
      band: band && ["high", "watch", "low"].includes(band) ? band : "all",
      auto: auto === "0" || auto === "1" ? auto : "all",
    },
    offset: (page - 1) * pageSize,
  };
}

function queueParams(filters: Filters) {
  const params = new URLSearchParams();
  if (filters.top !== undefined) params.set("top_pct", filters.top);
  if (filters.version !== undefined) params.set("model_version", filters.version);
  return params;
}

function riskHref(filters: Filters, offset: number) {
  const params = queueParams(filters);
  if (filters.search) params.set("search", filters.search);
  if (filters.band !== "all") params.set("band", filters.band);
  if (filters.auto !== "all") params.set("auto_renew", filters.auto);
  if (offset > 0) params.set("page", String(Math.floor(offset / pageSize) + 1));
  const query = params.toString();
  return query ? `/risk?${query}` : "/risk";
}

function RiskFiltersForm({
  applied,
  apply,
  clear,
}: {
  applied: Filters;
  apply: (filters: Filters) => void;
  clear: () => void;
}) {
  const [filters, setFilters] = useState<Filters>(applied);
  return (
    <form
      className="filters"
      onSubmit={(event) => {
        event.preventDefault();
        apply({ ...filters, search: filters.search.trim() });
      }}
    >
      <label htmlFor="search">
        Subscriber ID
        <input
          id="search"
          name="search"
          type="search"
          autoComplete="off"
          placeholder="e.g. SYN-00001…"
          spellCheck={false}
          pattern="[A-Za-z0-9\-]*"
          title="Use letters, digits and hyphens."
          maxLength={32}
          value={filters.search}
          onChange={(event) => setFilters({ ...filters, search: event.target.value })}
        />
      </label>
      <label htmlFor="band">
        Risk band
        <select
          id="band"
          name="band"
          value={filters.band}
          onChange={(event) => setFilters({ ...filters, band: event.target.value })}
        >
          <option value="all">Any band</option>
          <option value="high">High</option>
          <option value="watch">Watch</option>
          <option value="low">Lower</option>
        </select>
      </label>
      <label htmlFor="renewal">
        Auto-renew
        <select
          id="renewal"
          name="auto_renew"
          value={filters.auto}
          onChange={(event) => setFilters({ ...filters, auto: event.target.value })}
        >
          <option value="all">On or off</option>
          <option value="1">On</option>
          <option value="0">Off</option>
        </select>
      </label>
      <button type="submit" className="button primary">
        Apply filters
      </button>
      <button
        type="button"
        className="button secondary"
        onClick={() => {
          setFilters({ ...applied, ...emptyFilters });
          clear();
        }}
      >
        Clear
      </button>
    </form>
  );
}

export function Frame({
  view,
  children,
  refresh,
  cutoff,
  context,
}: {
  view: View;
  children: ReactNode;
  refresh: () => void;
  cutoff?: string;
  context?: ReactNode;
}) {
  const selected = views.find((v) => v.id === view) ?? views[0];
  return (
    <div className="app-shell">
      <a className="skip-link" href="#content">
        Skip to content
      </a>
      <header className="masthead">
        <div className="masthead-inner">
          <Link href="/" className="brand">
            <svg width="30" height="30" viewBox="0 0 32 32" fill="none" aria-hidden="true">
              <path
                d="M4 29V4h13a9 9 0 1 1 0 18h-1l7 7M11 29V11h6a2 2 0 1 1 0 4h-6"
                stroke="currentColor"
                strokeWidth="4"
              />
            </svg>
            RetentionOps
          </Link>
          <nav aria-label="Main navigation">
            {views.map(({ id, label, short, icon: Icon }) => (
              <Link
                key={id}
                href={id === "system" ? "/" : `/${id}`}
                className="nav-item"
                aria-label={label}
                aria-current={view === id ? "page" : undefined}
              >
                <Icon size={16} aria-hidden="true" />
                <span className="wide-label">{id === "system" ? short : label}</span>
                <span className="compact-label">{short}</span>
              </Link>
            ))}
          </nav>
          <span className="synthetic">
            <FlaskConical size={15} aria-hidden="true" /> Synthetic data
          </span>
        </div>
      </header>
      <div className="workspace">
        <main id="content">
          <div className="page-heading">
            <h1>{view === "system" ? "Retention review" : selected.label}</h1>
            {context}
            <div className="view-tools">
              {cutoff && (
                <span>
                  <CalendarDays size={15} aria-hidden="true" /> Cutoff {shortDate(cutoff)}
                </span>
              )}
              <button
                type="button"
                className="button secondary"
                aria-label="Refresh view"
                onClick={refresh}
              >
                <RefreshCw size={15} aria-hidden="true" /> Refresh
              </button>
            </div>
          </div>
          {children}
        </main>
        <footer>Historical synthetic data. Scores do not measure campaign impact.</footer>
      </div>
    </div>
  );
}

function Metrics({ data }: { data: WorkspaceData }) {
  const m = data.overview;
  return (
    <dl className="metric-strip">
      <div>
        <dt>Scored subscribers</dt>
        <dd>
          <span className="metric-value">{number(m.customers)}</span>
          <small>Cutoff {shortDate(m.score_cutoff)}</small>
        </dd>
      </div>
      <div>
        <dt>High-risk subscribers</dt>
        <dd>
          <span className="metric-value">{number(m.high_risk_customers)}</span>
          <small>Probability of at least 40%</small>
        </dd>
      </div>
      <div>
        <dt>Average predicted risk</dt>
        <dd>
          <span className="metric-value">{percent(m.mean_predicted_risk)}</span>
          <small>Across the scored cohort</small>
        </dd>
      </div>
      <div>
        <dt>Review capacity at 10%</dt>
        <dd>
          <span className="metric-value">{number(m.review_capacity)}</span>
          <small>Highest scores across all risk bands</small>
        </dd>
      </div>
    </dl>
  );
}

function CohortTrend({
  data,
  index,
  select,
}: {
  data: WorkspaceData;
  index: number;
  select: (index: number) => void;
}) {
  const { items } = data.cohorts;
  const selected = items[index] || items[items.length - 1];
  if (!selected) return <p>No mature cohort observations are available.</p>;
  const previous = items[index - 1];
  const difference = previous
    ? Math.round((selected.churn_rate - previous.churn_rate) * 1000) / 10
    : null;
  const max = Math.max(0.1, ...items.map((c) => c.churn_rate));
  return (
    <div className="cohort-visual">
      <div className="chart-summary" aria-live="polite">
        <div>
          <span className="muted">{shortDate(selected.as_of_date)}</span>
          <strong>{percent(selected.churn_rate)}</strong>
        </div>
        <p>
          {number(selected.churned)} churned / {number(selected.eligible)} eligible
          <br />
          <span className="muted">
            {data.status.event_release_id
              ? "No renewal from expiry through day 30"
              : "30-day churn simulated at each snapshot"}
          </span>
        </p>
      </div>
      <section className="cohort-chart" aria-label="Observed churn by mature cohort">
        {items.map((c, i) => (
          <button
            type="button"
            key={c.as_of_date}
            className={i === index ? "cohort-column selected" : "cohort-column"}
            aria-pressed={i === index}
            onClick={() => select(i)}
          >
            <span className="bar-label">{percent(c.churn_rate)}</span>
            <span className="chart-track" aria-hidden="true">
              <span className="chart-fill" style={{ height: `${(c.churn_rate / max) * 100}%` }} />
            </span>
            <span>{shortDate(c.as_of_date).split(" ").slice(1, 2).join("")}</span>
            <small>{c.partition}</small>
            <span className="visually-hidden">{shortDate(c.as_of_date)}: observed churn</span>
          </button>
        ))}
      </section>
      <p className="cohort-change" aria-live="polite">
        {difference === null ? (
          "First mature cohort. No earlier cutoff to compare."
        ) : (
          <>
            <strong>
              {difference > 0 ? "+" : ""}
              {difference.toFixed(1)} percentage {Math.abs(difference) === 1 ? "point" : "points"}
            </strong>{" "}
            vs. {shortDate(previous.as_of_date)} ({number(previous.churned)} of{" "}
            {number(previous.eligible)} churned).
          </>
        )}
      </p>
    </div>
  );
}

function CohortHistory({ data }: { data: WorkspaceData }) {
  const [index, setIndex] = useState(data.cohorts.items.length - 1);
  return (
    <section className="panel">
      <div className="section-heading">
        <h2>Cohort history</h2>
        <Link href="/cohorts" className="text-link">
          Explore cohorts
        </Link>
      </div>
      <CohortTrend data={data} index={index} select={setIndex} />
    </section>
  );
}

function RiskTable({ items, open }: { items: Risk[]; open: (row: Risk) => void }) {
  return (
    <ScrollArea label="Ranked subscriber table">
      <table className="risk-table">
        <thead>
          <tr>
            <th scope="col">Subscriber</th>
            <th scope="col">Churn risk</th>
            <th scope="col">Band</th>
            <th scope="col">Active days / 30</th>
            <th scope="col">Failed payments / 90d</th>
            <th scope="col">Auto-renew</th>
          </tr>
        </thead>
        <tbody>
          {items.map((row) => (
            <tr key={row.customer_id}>
              <td>
                <button
                  type="button"
                  id={`subscriber-${row.customer_id}`}
                  className="customer-link"
                  onClick={() => open(row)}
                >
                  {row.customer_id}
                </button>
                <small className="mobile-inputs">
                  <span>Active {row.active_days_30d}/30d</span>
                  <span>Failed payments {row.payment_failures_90d}/90d</span>
                  <span>Renew {row.auto_renew ? "on" : "off"}</span>
                </small>
              </td>
              <td>
                <div className="probability">
                  <strong>{percent(row.churn_probability)}</strong>
                  <span className="prob-track" aria-hidden="true">
                    <span style={{ width: `${row.churn_probability * 100}%` }} />
                  </span>
                </div>
              </td>
              <td>
                <span className={`badge ${row.risk_band}`}>{bandName[row.risk_band]}</span>
              </td>
              <td>{row.active_days_30d}</td>
              <td>{row.payment_failures_90d}</td>
              <td>{row.auto_renew ? "On" : "Off"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </ScrollArea>
  );
}

function Evaluation({ data }: { data: WorkspaceData }) {
  const m = data.overview;
  return (
    <section className="panel evaluation">
      <div className="section-heading">
        <h2>Holdout evaluation</h2>
        <span className="subtle-label">{modelNames[data.status.model_family]}</span>
      </div>
      <dl className="evaluation-grid">
        <div>
          <dt>Recall at top 10%</dt>
          <dd>
            <span className="metric-value">{percent(m.recall_at_10pct)}</span>
            <small>
              {number(m.captured_churners)} of {number(m.test_churned)} churners captured
            </small>
          </dd>
        </div>
        <div>
          <dt>Precision at top 10%</dt>
          <dd>
            <span className="metric-value">{percent(m.precision_at_10pct)}</span>
            <small>
              {number(m.captured_churners)} of {number(m.review_capacity)} selected subscribers
              churned
            </small>
          </dd>
        </div>
        <div>
          <dt>Average precision</dt>
          <dd>
            <span className="metric-value">{m.average_precision.toFixed(3)}</span>
            <small>Constant baseline {m.baseline_average_precision.toFixed(3)}</small>
          </dd>
        </div>
        <div>
          <dt>Brier score</dt>
          <dd>
            <span className="metric-value">{m.brier.toFixed(3)}</span>
            <small>Mean squared probability error (lower is better)</small>
          </dd>
        </div>
      </dl>
      <p className="caption">
        Synthetic test cohort · {shortDate(m.score_cutoff)} · ROC-AUC {m.roc_auc.toFixed(3)}
        <br />
        The review set covers the highest-scoring 10% of subscribers, rounded up to a whole person.
      </p>
    </section>
  );
}

function CohortsView({ data }: { data: WorkspaceData }) {
  const eventDerived = Boolean(data.status.event_release_id);
  const [index, setIndex] = useState(data.cohorts.items.length - 1);
  return (
    <>
      <section className="panel">
        <div className="section-heading">
          <h2>{eventDerived ? "Simulated renewal outcomes" : "Simulated snapshot outcomes"}</h2>
          <span className="subtle-label">Label freeze {shortDate(data.cohorts.label_freeze)}</span>
        </div>
        <CohortTrend data={data} index={index} select={setIndex} />
      </section>
      <section className="panel">
        <div className="section-heading">
          <h2>Cohort breakdown</h2>
          <span className="muted">
            {eventDerived ? "Eligible subscription opportunities" : "Eligible subscriber snapshots"}
          </span>
        </div>
        <ScrollArea label="Cohort breakdown">
          <table className="cohort-table">
            <thead>
              <tr>
                <th scope="col">Cutoff</th>
                <th scope="col">Partition</th>
                <th scope="col">Eligible</th>
                <th scope="col">Churned</th>
                <th scope="col">Churn rate</th>
                <th scope="col">Avg. active days</th>
                <th scope="col">Auto-renew share</th>
              </tr>
            </thead>
            <tbody>
              {data.cohorts.items.map((c, i) => (
                <tr key={c.as_of_date} aria-current={index === i ? "true" : undefined}>
                  <th scope="row">
                    {shortDate(c.as_of_date)}
                    <small className="mobile-partition">{c.partition}</small>
                  </th>
                  <td>
                    <span className="badge neutral">{c.partition}</span>
                  </td>
                  <td>{number(c.eligible)}</td>
                  <td>{number(c.churned)}</td>
                  <td>{percent(c.churn_rate)}</td>
                  <td>{c.mean_active_days.toFixed(1)}</td>
                  <td>{percent(c.auto_renew_share)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollArea>
        <p className="caption">
          {eventDerived
            ? "A subscriber can appear at multiple expiry dates, including after reactivation."
            : "Each monthly snapshot simulates a new outcome, even for a subscriber who previously churned."}
        </p>
      </section>
    </>
  );
}

function StatusView({ data }: { data: WorkspaceData }) {
  const s = data.status;
  return (
    <>
      <div className="two-column">
        <section className="panel">
          <h2>Published data</h2>
          <dl className="lineage">
            <dt>Feature origin</dt>
            <dd>{s.feature_origin}</dd>
            <dt>Source coverage</dt>
            <dd>
              {s.source_complete_through
                ? shortDate(s.source_complete_through)
                : "Snapshot source; event coverage unavailable"}
            </dd>
            <dt>Evaluation freeze</dt>
            <dd>{shortDate(s.evaluation_freeze)}</dd>
            <dt>Eligible feature rows</dt>
            <dd>{number(data.cohorts.items.reduce((sum, c) => sum + c.eligible, 0))}</dd>
            <dt>Input event revisions</dt>
            <dd>
              {s.quality.input_event_revisions !== undefined
                ? number(Number(s.quality.input_event_revisions))
                : "Not available for snapshot source"}
            </dd>
            <dt>Excluded unknown subscriptions</dt>
            <dd>{s.quality.excluded_no_known_subscription ?? "Not available"}</dd>
          </dl>
          <SourceCheck status={s} cohorts={data.cohorts.items} />
        </section>
        <section className="panel">
          <h2>Model release</h2>
          <dl className="lineage">
            <dt>Estimator</dt>
            <dd>{modelNames[s.model_family]}</dd>
            <dt>Selected candidate</dt>
            <dd>{s.selected_candidate}</dd>
            <dt>Validation average precision</dt>
            <dd>{s.validation_average_precision?.toFixed(3) ?? "Legacy fixed baseline"}</dd>
            <dt>Trained</dt>
            <dd>{timestamp(s.trained_at)}</dd>
            <dt>Scored cohort</dt>
            <dd>
              {shortDate(data.overview.score_cutoff)} · {number(data.overview.customers)}{" "}
              subscribers
            </dd>
            <dt>Model inputs</dt>
            <dd>{s.features.map((f) => featureNames[f] || f).join(", ")}</dd>
          </dl>
          <details className="hash-details">
            <summary>Source and artifact identifiers</summary>
            <dl className="lineage">
              <dt>Model version</dt>
              <dd>
                <code>{s.model_version}</code>
              </dd>
              <dt>Event release</dt>
              <dd>
                <code>{s.event_release_id || "No event source"}</code>
              </dd>
              <dt>Snapshot release</dt>
              <dd>
                <code>{s.source_release_id}</code>
              </dd>
              <dt>Dataset SHA-256</dt>
              <dd>
                <code>{s.dataset_sha256}</code>
              </dd>
              <dt>Model SHA-256</dt>
              <dd>
                <code>{s.model_sha256}</code>
              </dd>
            </dl>
          </details>
        </section>
      </div>
      <InputShifts data={data} />
      <InputRevisions data={data} />
      <ModelEvidence data={data} />
      <section className="panel">
        <div className="section-heading">
          <h2>Recent pipeline runs</h2>
          <span className="subtle-label">Actual local job attempts</span>
        </div>
        <UnfinishedNotice attempts={s.unfinished} />
        <RunHistoryTable
          runs={s.runs}
          label="Pipeline run history"
          emptyMessage="No pipeline run history has been recorded for this publication."
        />
        <p className="caption">
          A failed attempt preserves the last successful publication. Job completion time and
          historical data cutoff describe different kinds of freshness.
        </p>
      </section>
      <section className="panel limitations">
        <h2>Interpretation and limits</h2>
        <ul>
          {s.limitations.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      </section>
    </>
  );
}

export function UnfinishedNotice({ attempts }: { attempts: JobPage["unfinished"] }) {
  if (!attempts) return null;
  const { count, oldest_mode, oldest_run_id, oldest_started_at } = attempts;
  return (
    <details className="notice unfinished">
      <summary>
        {count === 1 ? "1 attempt has" : `${number(count)} attempts have`} no recorded finish
      </summary>
      <p>
        {count === 1 ? "Attempt" : "Oldest attempt"}: {runNames[oldest_mode] || oldest_mode},
        started {timestamp(oldest_started_at)}. Run ID: <code>{oldest_run_id}</code>
      </p>
      <p>
        A start record does not confirm that the process is still active. Check the process before
        retrying.
      </p>
    </details>
  );
}

export function RunHistoryTable({
  runs,
  label,
  emptyMessage,
}: {
  runs: JobPage["items"];
  label: string;
  emptyMessage: string;
}) {
  if (!runs.length) return <p>{emptyMessage}</p>;
  return (
    <>
      {runs.some((r) => r.state === "failed" && r.error_type === "LabelEmbargoError") && (
        <p className="notice">
          LabelEmbargoError: a label arrived after its monthly deadline. Check renewal corrections
          with <code>inspect-inputs</code>. Moving the evaluation freeze later cannot extend an
          earlier month’s deadline.
        </p>
      )}
      <ReplayDifferences runs={runs} />
      <ScrollArea label={label}>
        <table className="run-table">
          <thead>
            <tr>
              <th scope="col">Started</th>
              <th scope="col">Pipeline</th>
              <th scope="col">State</th>
              <th scope="col">Output rows</th>
              <th scope="col">Duration</th>
              <th scope="col">Error type</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.run_id}>
                <td>{timestamp(run.started_at)}</td>
                <td>
                  {runNames[run.mode] || run.mode}
                  {run.state === "failed" &&
                    (run.error_type === "ActivityDeliveryMismatch" ||
                      run.error_type === "SourceDeliveryMismatch") && (
                      <small>Run {run.run_id.slice(0, 8)}</small>
                    )}
                  <small className="run-meta">{timestamp(run.started_at)}</small>
                  {run.error_type && <small className="run-meta">Error: {run.error_type}</small>}
                </td>
                <td>
                  <span
                    className={`badge ${run.state === "succeeded" ? "low" : run.state === "failed" ? "high" : "watch"}`}
                  >
                    {run.state === "running" ? "running (last recorded)" : run.state}
                  </span>
                  <small className="run-meta">
                    {run.output_rows !== null && `${number(run.output_rows)} rows · `}
                    {run.elapsed_seconds === null
                      ? "Duration not recorded"
                      : `${run.elapsed_seconds.toFixed(2)}s`}
                  </small>
                </td>
                <td>{run.output_rows === null ? "—" : number(run.output_rows)}</td>
                <td>
                  {run.elapsed_seconds === null
                    ? "Not recorded"
                    : `${run.elapsed_seconds.toFixed(2)}s`}
                </td>
                <td>{run.error_type || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
      {runs.some((run) => run.state === "running") && (
        <p className="caption">
          A running state is the last recorded state; it does not confirm that the process is still
          active. Check the process before retrying.
        </p>
      )}
    </>
  );
}

type DetailState =
  | { kind: "loading"; id: string }
  | { kind: "error"; id: string; message: string }
  | { kind: "ready"; data: Customer }
  | null;

export default function Workspace({ view }: { view: View }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { filters: applied, offset } = riskLocation(searchParams);
  const ambiguousLink =
    (view === "risk" && riskKeys.some((key) => searchParams.getAll(key).length > 1)) ||
    (view === "status" && searchParams.getAll("model_version").length > 1);
  const [refresh, setRefresh] = useState(0);
  const [result, setResult] = useState<{
    key: string;
    data?: WorkspaceData;
    error?: string;
    jobs?: JobPage;
    reviewError?: boolean;
  } | null>(null);
  const [detail, setDetail] = useState<DetailState>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const detailRequest = useRef<AbortController | null>(null);
  const focusPage = useRef<number | null>(null);
  const query = view === "risk" ? queueParams(applied) : new URLSearchParams();
  if (view === "status" && applied.version !== undefined)
    query.set("model_version", applied.version);
  query.set("limit", String(pageSize));
  query.set("offset", String(view === "risk" ? offset : 0));
  if (view === "risk") {
    if (applied.search) query.set("search", applied.search);
    query.set("band", applied.band);
    if (applied.auto !== "all") query.set("auto_renew", applied.auto);
  }
  const queryVersion = query.get("model_version");
  const path = `workspace?${query.toString()}`;
  const key = `${path}|${refresh}`;
  useEffect(() => {
    if (ambiguousLink) return;
    const controller = new AbortController();
    readData<WorkspaceData>(path, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.risk.model_version !== data.overview.model_version ||
          data.status.model_version !== data.overview.model_version ||
          data.cohorts.model_version !== data.overview.model_version ||
          (queryVersion && data.risk.model_version !== queryVersion)
        ) {
          throw new ReviewConflict("The returned ranking does not match the selected release.");
        }
        setResult({ key, data });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        const message =
          error instanceof Error ? error.message : "Published results are unavailable.";
        if (error instanceof ReviewConflict) {
          setResult({ key, error: message, reviewError: true });
          return;
        }
        setResult({ key, error: message });
        readData<JobPage>("jobs", controller.signal)
          .then((jobs) => {
            if (!controller.signal.aborted) setResult({ key, error: message, jobs });
          })
          .catch(() => {
            // Keep the primary workspace error visible when independent history is also unavailable.
          });
      });
    return () => controller.abort();
  }, [path, key, queryVersion, ambiguousLink]);
  useEffect(() => () => detailRequest.current?.abort(), []);
  const reload = () => setRefresh((current) => current + 1);
  const current = !ambiguousLink && result?.key === key ? result : null;
  const data = current?.data;
  useEffect(() => {
    if (!current || focusPage.current === null) return;
    const first = current.data?.risk.items[0];
    if (first && view === "risk" && offset === focusPage.current) {
      document.getElementById(`subscriber-${first.customer_id}`)?.focus();
    }
    focusPage.current = null;
  }, [current, view, offset]);
  if (ambiguousLink || current?.reviewError)
    return (
      <Frame view={view} refresh={reload}>
        <section className="state-panel" role="alert">
          <h2>{view === "status" ? "Check the active release" : "Choose a new review queue"}</h2>
          <p>
            {view === "status"
              ? ambiguousLink
                ? "Use only one model version for an input comparison."
                : "This link does not match the active release. Check the published inputs on System again."
              : ambiguousLink
                ? "The link repeats a review parameter. Use each parameter only once."
                : current?.error}
          </p>
          <Link href="/" className="button primary">
            Return to retention review
          </Link>
        </section>
      </Frame>
    );
  if (!current)
    return (
      <Frame view={view} refresh={reload}>
        <section className="state-panel" role="status" aria-live="polite">
          <div className="loading-bars" aria-hidden="true">
            <i />
            <i />
            <i />
          </div>
          <h2>Loading published results</h2>
          <p>Checking the active data and model publication.</p>
        </section>
      </Frame>
    );
  if (!data)
    return (
      <Frame view={view} refresh={reload}>
        <section className="state-panel error-state" role="alert">
          <span className="badge high">Data unavailable</span>
          <h2>Results could not be loaded</h2>
          <p>{current.error}</p>
          <button type="button" className="button primary" onClick={reload}>
            Retry
          </button>
          <p className="caption">
            {!current.jobs ? (
              "Publication state could not be confirmed. Retry when the data service is available."
            ) : current.jobs.publication_present ? (
              <>
                Score readiness is unconfirmed for the existing publication. Check the{" "}
                <Link className="text-link" href="/">
                  System dashboard
                </Link>{" "}
                before retrying.
              </>
            ) : (
              "No successful publication exists yet. Retry after a valid pipeline run completes."
            )}
          </p>
        </section>
        {current.jobs && (
          <section className="panel">
            <div className="section-heading">
              <h2>Latest pipeline attempts</h2>
              <span className="subtle-label">Actual local job history</span>
            </div>
            <UnfinishedNotice attempts={current.jobs.unfinished} />
            <RunHistoryTable
              runs={current.jobs.items}
              label="Latest pipeline attempts"
              emptyMessage="No pipeline attempt has been recorded."
            />
          </section>
        )}
      </Frame>
    );

  const displayedVersion = data.overview.model_version;
  const visibleRows = view === "overview" ? data.risk.items.slice(0, 5) : data.risk.items;
  const currentId = detail?.kind === "ready" ? detail.data.customer_id : detail?.id;
  const selectedIndex = visibleRows.findIndex((row) => row.customer_id === currentId);
  async function openCustomer(row: Risk) {
    detailRequest.current?.abort();
    const request = new AbortController();
    detailRequest.current = request;
    setDetail({ kind: "loading", id: row.customer_id });
    if (!dialog.current?.open) dialog.current?.showModal();
    try {
      const customer = await readData<Customer>(
        `customers/${row.customer_id}?model_version=${displayedVersion}`,
        request.signal,
      );
      if (request.signal.aborted || !dialog.current?.open) return;
      if (
        customer.customer_id !== row.customer_id ||
        customer.model_version !== displayedVersion ||
        customer.source_release_id !== data?.status.source_release_id ||
        customer.as_of_date !== row.as_of_date ||
        customer.churn_probability !== row.churn_probability ||
        !data ||
        !matchesExplanation(customer, data.status, row)
      ) {
        throw new Error(
          "These details do not match the selected score. Close the review and refresh.",
        );
      }
      setDetail({ kind: "ready", data: customer });
    } catch (error) {
      if (!request.signal.aborted)
        setDetail({
          kind: "error",
          id: row.customer_id,
          message: error instanceof Error ? error.message : "Details are unavailable.",
        });
    }
  }
  function changePage(nextOffset: number) {
    focusPage.current = nextOffset;
    router.push(riskHref(applied, nextOffset), { scroll: false });
  }
  function clear() {
    router.push(riskHref({ ...applied, ...emptyFilters }, 0), { scroll: false });
  }

  return (
    <Frame view={view} refresh={reload} cutoff={data.overview.score_cutoff}>
      {view === "overview" && (
        <>
          <Metrics data={data} />
          <Campaign key={displayedVersion} overview={data.overview} />
          <div className="overview-grid">
            <CohortHistory data={data} />
            <section className="review-note">
              <h2>Highest scores</h2>
              <p>
                <strong>{number(data.overview.captured_churners)}</strong> of{" "}
                {number(data.overview.review_capacity)} churned
              </p>
              <dl>
                <dt>Top 10% churn rate</dt>
                <dd>{percent(data.overview.precision_at_10pct)}</dd>
                <dt>All scored subscribers</dt>
                <dd>{percent(data.overview.observed_churn_rate)}</dd>
              </dl>
              <Link
                className="button primary"
                href={riskHref({ ...emptyFilters, top: "10", version: displayedVersion }, 0)}
              >
                Review top 10%
              </Link>
            </section>
          </div>
          <section className="panel">
            <div className="section-heading">
              <div>
                <h2>Highest-risk subscribers</h2>
                <p className="caption">
                  Top five in the scored cohort. Open a subscriber to inspect their features.
                </p>
              </div>
              <Link
                href={riskHref({ ...emptyFilters, version: displayedVersion }, 0)}
                className="text-link"
              >
                View full ranking
              </Link>
            </div>
            <RiskTable items={visibleRows} open={openCustomer} />
          </section>
          <Evaluation data={data} />
        </>
      )}
      {view === "risk" && (
        <>
          <div className="risk-context">
            {applied.top ? (
              <p>
                <strong>Top {Number(applied.top)}% queue</strong> (
                {number(Math.ceil((data.overview.customers * Number(applied.top)) / 100))} of{" "}
                {number(data.overview.customers)}){" "}
                <Link
                  className="text-link"
                  href={riskHref({ ...emptyFilters, version: displayedVersion }, 0)}
                >
                  Show all subscribers
                </Link>
              </p>
            ) : (
              <p>
                <strong>{number(data.overview.customers)}</strong> scored subscribers
              </p>
            )}
            <p>
              High ≥40% <span /> Watch 20–&lt;40% <span /> Lower &lt;20%
            </p>
          </div>
          <section className="panel risk-panel">
            <RiskFiltersForm
              key={path}
              applied={applied}
              apply={(filters) => router.push(riskHref(filters, 0), { scroll: false })}
              clear={clear}
            />
            <div className="table-caption">
              <h2>Ranked subscribers</h2>
              <span role="status">{number(data.risk.total)} matches</span>
            </div>
            {data.risk.items.length ? (
              <RiskTable items={visibleRows} open={openCustomer} />
            ) : data.risk.total ? (
              <div className="empty-state">
                <h3>This page is outside the current results</h3>
                <p>The published cohort or result count may have changed. Open the first page.</p>
                <button type="button" className="button secondary" onClick={() => changePage(0)}>
                  Go to first page
                </button>
              </div>
            ) : (
              <div className="empty-state">
                <h3>No subscribers match these filters</h3>
                <p>Try a different subscriber ID or broaden the risk and renewal filters.</p>
                <button type="button" className="button secondary" onClick={clear}>
                  Clear filters
                </button>
              </div>
            )}
            <div className="pagination">
              <p>
                {data.risk.items.length
                  ? `${offset + 1}–${Math.min(offset + pageSize, data.risk.total)} of ${number(data.risk.total)}`
                  : data.risk.total
                    ? `0 shown of ${number(data.risk.total)} matches`
                    : "0 results"}
              </p>
              <div>
                <button
                  type="button"
                  className="button secondary"
                  disabled={offset === 0}
                  onClick={() => changePage(Math.max(0, offset - pageSize))}
                  aria-label="Previous page"
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="button secondary"
                  disabled={offset + pageSize >= data.risk.total}
                  onClick={() => changePage(offset + pageSize)}
                  aria-label="Next page"
                >
                  Next
                </button>
              </div>
            </div>
          </section>
        </>
      )}
      {view === "cohorts" && <CohortsView data={data} />}
      {view === "status" && <StatusView data={data} />}
      <dialog
        ref={dialog}
        className="customer-dialog"
        aria-labelledby="customer-title"
        onClose={() => {
          detailRequest.current?.abort();
          if (currentId) document.getElementById(`subscriber-${currentId}`)?.focus();
          setDetail(null);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            dialog.current?.close();
          }
        }}
      >
        <div className="dialog-content">
          <div className="section-heading">
            <h2 id="customer-title">Subscriber review</h2>
            <button
              type="button"
              className="icon-button"
              aria-label="Close customer details"
              onClick={() => dialog.current?.close()}
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          {selectedIndex >= 0 && (
            <div className="detail-stepper">
              <button
                type="button"
                className="button secondary"
                aria-label="Previous subscriber"
                disabled={selectedIndex === 0}
                onClick={() => openCustomer(visibleRows[selectedIndex - 1])}
              >
                <ChevronLeft size={15} aria-hidden="true" />
                Previous
              </button>
              <span aria-live="polite">
                {selectedIndex + 1} of {visibleRows.length}
                <span className="visually-hidden"> on this page</span>
              </span>
              <button
                type="button"
                className="button secondary"
                aria-label="Next subscriber"
                disabled={selectedIndex === visibleRows.length - 1}
                onClick={() => openCustomer(visibleRows[selectedIndex + 1])}
              >
                Next
                <ChevronRight size={15} aria-hidden="true" />
              </button>
            </div>
          )}
          {detail?.kind === "loading" && <p role="status">Loading {detail.id}…</p>}
          {detail?.kind === "error" && <p role="alert">{detail.message}</p>}
          {detail?.kind === "ready" && (
            <>
              <p className="detail-id" aria-live="polite">
                {detail.data.customer_id}
              </p>
              <div className="detail-risk">
                <strong>{percent(detail.data.churn_probability)}</strong>
                <span className={`badge ${detail.data.risk_band}`}>
                  {bandName[detail.data.risk_band]} risk
                </span>
              </div>
              <p className="caption">
                Historical churn probability at {shortDate(detail.data.as_of_date)}
              </p>
              <ScoreEvidence customer={detail.data} />
              <h3>Observed inputs</h3>
              <dl className="feature-list">
                {Object.entries(detail.data.features).map(([name, value]) => (
                  <div key={name}>
                    <dt>{featureNames[name] || name}</dt>
                    <dd>{name === "auto_renew" ? (value ? "On" : "Off") : value}</dd>
                  </div>
                ))}
              </dl>
              <div className="detail-provenance">
                <p>Latest contributing event: {shortDate(detail.data.feature_max_event_at)}</p>
                <p>Latest source availability: {shortDate(detail.data.source_max_available_at)}</p>
                <p className="caption">
                  These are observed model inputs, not causal explanations. The score and details
                  use the same pinned model release.
                </p>
                <details>
                  <summary>Model and source identifiers</summary>
                  <code>{detail.data.model_version}</code>
                  <code>{detail.data.source_release_id}</code>
                </details>
              </div>
            </>
          )}
        </div>
      </dialog>
    </Frame>
  );
}
