import { Cpu } from "lucide-react";
import { useState } from "react";
import {
  createLocalInsight,
  type DataQualitySummary,
  type LocalInsight,
  shortDate,
  timestamp,
} from "../lib/data";

type InsightState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "stale"; message: string }
  | { kind: "error"; message: string }
  | { kind: "result"; data: LocalInsight };

const insightReason: Record<NonNullable<LocalInsight["reason"]>, string> = {
  no_publication: "No release is active. Refresh the dashboard to check publication status.",
  publication_unavailable: "The active publication could not be verified. Refresh the dashboard.",
  publication_changed: "The publication changed during generation. Refresh the dashboard.",
  runtime_unavailable: "The local Ollama runtime is not responding. Start Ollama and try again.",
  model_not_installed: "Install the configured model in Ollama, then try again.",
  timeout: "Local inference took too long. Check Ollama and try again.",
  runtime_busy: "Another local insight is being generated. Wait for it to finish.",
  rate_limited: "Wait 10 seconds between local insight requests, then retry.",
  invalid_response: "The local model returned an unsupported response. No insight was shown.",
  local_only_unverified:
    "Ollama could not confirm local-only mode. Restart it with OLLAMA_NO_CLOUD=1 and check /api/status.",
  unsafe_runtime_url:
    "The model endpoint is outside the approved local boundary. Use the native local setup.",
};

// Model output never supplies a URL. Stay on this exact snapshot of the dashboard.
const evidence: Record<
  NonNullable<LocalInsight["next_step_id"]>,
  { href: string; label: string }
> = {
  review_cohort_denominators: { href: "#cohort-evidence", label: "Review cohort counts" },
  compare_validation_and_holdout: { href: "#model-evidence", label: "Compare average precision" },
  confirm_source_watermark: { href: "#source-evidence", label: "Check source coverage" },
};

export function InsightPanel({
  quality,
  signal,
  refresh,
}: {
  quality: DataQualitySummary | null;
  signal: AbortSignal;
  refresh: () => void;
}) {
  const [state, setState] = useState<InsightState>({ kind: "idle" });

  async function requestInsight() {
    if (!quality) return;
    setState({ kind: "loading" });
    try {
      const result = await createLocalInsight(signal);
      if (signal.aborted) return;
      if (
        result.reason === "publication_changed" ||
        result.reason === "publication_unavailable" ||
        result.reason === "no_publication"
      ) {
        setState({ kind: "stale", message: insightReason[result.reason] });
        return;
      }
      if (
        result.status === "ready" &&
        (result.model_version !== quality.model_version ||
          result.source_release_id !== quality.source_release_id ||
          result.score_cutoff !== quality.score_cutoff)
      ) {
        setState({
          kind: "stale",
          message: "This insight belongs to a different release. Refresh the dashboard.",
        });
        return;
      }
      setState({ kind: "result", data: result });
    } catch (error) {
      if (!signal.aborted) {
        setState({
          kind: "error",
          message: error instanceof Error ? error.message : "Local insight is unavailable.",
        });
      }
    }
  }

  const result = state.kind === "result" ? state.data : null;
  const next = result?.next_step_id ? evidence[result.next_step_id] : null;
  return (
    <section className="local-insight" aria-labelledby="local-insight-heading">
      <div className="briefing-heading">
        <Cpu size={18} aria-hidden="true" />
        <h2 id="local-insight-heading">Local AI review</h2>
      </div>
      {result?.status === "ready" ? (
        <div className="insight-result" role="status">
          <p className="caption">
            Advisory only. {result.model}, {timestamp(result.generated_at)}
          </p>
          <ul>
            {result.observations?.map((observation) => (
              <li key={observation.id}>{observation.text}</li>
            ))}
          </ul>
          {next && (
            <a className="text-link" href={next.href}>
              {next.label}
            </a>
          )}
          {result.score_cutoff && (
            <p className="caption">
              Cutoff {shortDate(result.score_cutoff)}. Historical results only.
            </p>
          )}
        </div>
      ) : (
        <>
          {state.kind === "idle" && (
            <p>
              {quality
                ? "Ask Ollama to flag one or two findings. Only synthetic totals and metrics go to the local model."
                : "A verified publication is required to generate an insight."}
            </p>
          )}
          {state.kind === "loading" && (
            <p role="status">Asking the local model to select verified findings…</p>
          )}
          {state.kind === "stale" && (
            <p className="system-warning" role="alert">
              {state.message}
            </p>
          )}
          {state.kind === "error" && (
            <p className="system-warning" role="alert">
              {state.message}
            </p>
          )}
          {result?.reason && <p role="status">{insightReason[result.reason]}</p>}
          <div className="briefing-actions">
            <button
              type="button"
              className="button secondary"
              onClick={state.kind === "stale" ? refresh : requestInsight}
              disabled={!quality || state.kind === "loading"}
            >
              {state.kind === "stale"
                ? "Refresh dashboard"
                : state.kind === "loading"
                  ? "Generating locally…"
                  : "Generate insight"}
            </button>
            {quality && state.kind !== "stale" && (
              <a className="text-link" href="#model-evidence">
                Inspect metrics
              </a>
            )}
          </div>
        </>
      )}
    </section>
  );
}
