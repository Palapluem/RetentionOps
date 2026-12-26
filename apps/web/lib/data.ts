import type { components } from "./schema";

export type WorkspaceData = components["schemas"]["Workspace"];
export type Risk = components["schemas"]["RiskItem"];
export type Cohort = components["schemas"]["Cohort"];
export type Customer = components["schemas"]["CustomerDetail"];
export type JobPage = components["schemas"]["JobPage"];
export type SystemData = components["schemas"]["SystemStatus"];
export type DataQualitySummary = components["schemas"]["DataQualitySummary"];
export type LocalInsight = components["schemas"]["LocalInsight"];

export const modelNames: Record<components["schemas"]["ModelStatus"]["model_family"], string> = {
  logistic_regression: "Logistic Regression",
  hist_gradient_boosting: "Histogram Gradient Boosting",
  lightgbm: "LightGBM",
};

export class ReviewConflict extends Error {}

export async function readData<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/retention/${path}`, { signal, cache: "no-store" });
  const body = await response.json();
  if (response.status === 409) throw new ReviewConflict(body.detail);
  if (
    response.status === 422 &&
    path.startsWith("workspace?") &&
    (path.includes("top_pct=") || path.includes("model_version="))
  ) {
    throw new ReviewConflict(
      "This link needs a valid review size and release. Select them on the dashboard.",
    );
  }
  if (!response.ok)
    throw new Error(typeof body.detail === "string" ? body.detail : "Check the filters and retry.");
  return body as T;
}

export async function createLocalInsight(signal?: AbortSignal): Promise<LocalInsight> {
  const response = await fetch("/api/retention/insights", {
    method: "POST",
    signal,
    cache: "no-store",
  });
  const body = await response.json();
  if (!response.ok)
    throw new Error(
      typeof body.detail === "string" ? body.detail : "Local insight is unavailable.",
    );
  return body as LocalInsight;
}

export const percent = (value: number) => `${(value * 100).toFixed(1)}%`;
export const number = (value: number) => new Intl.NumberFormat("en-GB").format(value);
export const shortDate = (value: string) =>
  new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${value.slice(0, 10)}T00:00:00Z`));
export const timestamp = (value: string) =>
  `${new Intl.DateTimeFormat("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "Asia/Bangkok",
  }).format(new Date(value))} ICT`;
