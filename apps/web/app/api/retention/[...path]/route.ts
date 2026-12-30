import { type NextRequest, NextResponse } from "next/server";

const resources = new Set([
  "workspace",
  "overview",
  "risk",
  "cohorts",
  "model-status",
  "jobs",
  "system-status",
]);
const reviewQueries = new Set([
  "limit",
  "offset",
  "search",
  "band",
  "auto_renew",
  "model_version",
  "top_pct",
]);
const getQueries: Record<string, Set<string>> = {
  "system-status": new Set(["quality_run", "model_version"]),
  workspace: reviewQueries,
  risk: reviewQueries,
  customers: new Set(["model_version"]),
};
const insightHosts = new Set([
  "127.0.0.1:3000",
  "localhost:3000",
  "127.0.0.1:3100",
  "localhost:3100",
]);

function publishedResponse(response: Response, body: unknown) {
  const headers = new Headers({ "Cache-Control": "no-store" });
  // Only forward the API's documented busy signal, not arbitrary upstream headers.
  if (response.status === 503 && response.headers.get("Retry-After") === "1") {
    headers.set("Retry-After", "1");
  }
  return NextResponse.json(body, { status: response.status, headers });
}

export async function GET(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const allowed =
    (path.length === 1 && resources.has(path[0])) ||
    (path.length === 2 && path[0] === "customers" && /^SYN-[0-9]{5,7}$/.test(path[1]));
  if (!allowed) return NextResponse.json({ detail: "Resource not found" }, { status: 404 });
  for (const key of request.nextUrl.searchParams.keys()) {
    if (!getQueries[path[0]]?.has(key)) {
      return NextResponse.json({ detail: "Unsupported query parameter" }, { status: 400 });
    }
  }
  const target = new URL(
    `/api/v1/${path.join("/")}`,
    process.env.RETENTIONOPS_API_URL || "http://127.0.0.1:8000",
  );
  target.search = request.nextUrl.search;
  try {
    const response = await fetch(target, {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(5000),
    });
    return publishedResponse(response, await response.json());
  } catch {
    return NextResponse.json(
      { detail: "Published data is unavailable. Retry after the data service recovers." },
      { status: 503 },
    );
  }
}

export async function POST(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (path.length !== 1 || path[0] !== "insights") {
    return NextResponse.json({ detail: "Resource not found" }, { status: 404 });
  }
  const host = request.headers.get("host");
  if (host === null || !insightHosts.has(host)) {
    return NextResponse.json({ detail: "Local dashboard host required" }, { status: 403 });
  }
  // Next.js normalizes loopback URLs; compare the browser origin against the approved Host.
  if (request.headers.get("origin") !== `http://${host}`) {
    return NextResponse.json({ detail: "Same-origin request required" }, { status: 403 });
  }
  const target = new URL(
    "/api/v1/insights",
    process.env.RETENTIONOPS_API_URL || "http://127.0.0.1:8000",
  );
  try {
    // Discard caller input: the API builds its prompt from its own allowlisted aggregates.
    const response = await fetch(target, {
      method: "POST",
      redirect: "error",
      headers: { "X-RetentionOps-Local-Insight": "generate" },
      cache: "no-store",
      signal: AbortSignal.timeout(50_000),
    });
    return publishedResponse(response, await response.json());
  } catch {
    return NextResponse.json(
      { detail: "Local insight is unavailable. The dashboard remains available." },
      { status: 503 },
    );
  }
}
