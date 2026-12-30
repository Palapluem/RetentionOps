import AxeBuilder from "@axe-core/playwright";
import { expect, type Route, test } from "@playwright/test";
import type { LocalInsight, SystemData } from "../lib/data";

function readyInsight(system: SystemData): LocalInsight {
  const quality = system.quality_summary;
  if (!quality) throw new Error("A verified release is required");
  return {
    status: "ready",
    generated_at: system.observed_at,
    model: "qwen3:4b-instruct",
    source_release_id: quality.source_release_id,
    model_version: quality.model_version,
    score_cutoff: quality.score_cutoff,
    advisory_only: true,
    observations: [
      {
        id: "test_cohort_mature",
        text: `The evaluated test cohort has ${quality.test_cohort_rows} mature rows.`,
      },
    ],
    next_step_id: "review_cohort_denominators",
    next_step: "Review eligible and churned denominators across the cohorts.",
    reason: null,
  };
}

test("the standalone dashboard advertises a working local tab icon", async ({ page, request }) => {
  await page.goto("/");
  const href = await page
    .locator('link[rel="icon"]')
    .first()
    .getAttribute("href", { timeout: 3000 });
  if (!href) throw new Error("Missing icon URL");
  const icon = new URL(href, page.url());
  expect(icon.origin).toBe(new URL(page.url()).origin);
  const response = await request.get(icon.href);
  expect(response.ok()).toBe(true);
  expect(response.headers()["content-type"]).toMatch(/^image\//);
});

test("home shows the actual local system release and source boundary", async ({
  page,
  request,
}) => {
  const response = await request.get("/api/retention/system-status");
  expect(response.ok()).toBeTruthy();
  const actual = await response.json();
  expect(actual.publication_state).toBe("ready");
  expect(actual.model_artifact_state).toBe("verified");
  expect(actual.quality_summary.reconciliation_status).toBe("verified");
  expect(actual.quality_summary.scored_rows).toBe(actual.scored_customers);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Retention review", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "The active release is serving" })).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Local pipeline stages" }).getByRole("listitem"),
  ).toHaveCount(5);
  await expect(page.getByText(actual.active_release.model_version, { exact: true })).toBeVisible();
  await page.getByText("Source & artifact evidence", { exact: true }).click();
  await expect(
    page.locator("#release-evidence").getByText(actual.active_release.event_release_id, {
      exact: true,
    }),
  ).toBeVisible();
  await expect(page.getByText(actual.active_release.model_sha256, { exact: true })).toBeVisible();
  expect(actual.active_release.publication_sha256).toMatch(/^[0-9a-f]{64}$/);
  await expect(page.getByText("Content verified", { exact: true })).toBeVisible();
  await expect(
    page.getByText(actual.active_release.publication_sha256, { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(`${actual.scored_customers} rows reconciled`, { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("Simulated labels", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Data quality & model health" })).toBeVisible();
  const quality = actual.quality_summary;
  const metrics = page.getByRole("region", { name: "Data quality & model health" });
  await expect(metrics).toContainText(
    `${quality.captured_churners} of ${quality.test_churned} churners`,
  );
  await expect(metrics).toContainText(
    `${quality.captured_churners} of ${quality.review_capacity} selected`,
  );
  await expect(metrics).toContainText(`${(100 * quality.recall_at_10pct).toFixed(1)}% recall`);
  await expect(metrics).toContainText(
    `${(100 * quality.precision_at_10pct).toFixed(1)}% precision`,
  );
  await expect(metrics).toContainText("Mean squared probability error");
  const comparison = page.getByRole("region", { name: "Average precision comparison" });
  await expect(comparison.getByRole("definition")).toHaveText([
    quality.validation_average_precision.toFixed(3),
    quality.test_average_precision.toFixed(3),
    quality.baseline_average_precision.toFixed(3),
  ]);
  await expect(page.getByRole("table", { name: "Mature cohort denominators" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Generate insight" })).toBeEnabled();
  await expect(page.getByRole("definition").filter({ hasText: /^Not connected/ })).toBeVisible();
  await expect(page.getByRole("region", { name: "System pipeline attempts" })).toContainText(
    "succeeded",
  );
  await page.getByRole("link", { name: "Overview", exact: true }).click();
  await expect(page).toHaveURL(/\/overview$/);
  await expect(page.getByRole("heading", { name: "Holdout evaluation" })).toBeVisible();
  const family: NonNullable<SystemData["active_release"]>["model_family"] =
    actual.active_release.model_family;
  const estimator = {
    logistic_regression: "Logistic Regression",
    hist_gradient_boosting: "Histogram Gradient Boosting",
    lightgbm: "LightGBM",
  }[family];
  await expect(page.locator(".evaluation .subtle-label")).toHaveText(estimator);
});

for (const [family, label] of [
  ["hist_gradient_boosting", "Histogram Gradient Boosting"],
  ["lightgbm", "LightGBM"],
] as const) {
  test(`System and workspace identify ${label} without assuming Logistic Regression`, async ({
    page,
    request,
  }) => {
    const system = await (await request.get("/api/retention/system-status")).json();
    system.active_release.model_family = family;
    const workspace = await (await request.get("/api/retention/workspace")).json();
    workspace.status.model_family = family;
    await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
    await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: workspace }));
    await page.goto("/");
    await expect(page.getByText(label, { exact: true })).toBeVisible();
    await page.goto("/overview");
    await expect(page.locator(".evaluation .subtle-label")).toHaveText(label);
    await page.goto("/status");
    await expect(page.getByText(label, { exact: true })).toBeVisible();
  });
}

test("System distinguishes legacy checks and shows restore attempts", async ({ page, request }) => {
  const system = await (await request.get("/api/retention/system-status")).json();
  system.active_release.publication_sha256 = null;
  system.runs[0].mode = "restore-release";
  system.runs[0].state = "failed";
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.goto("/");
  await expect(page.getByText(/Legacy checks only/)).toBeVisible();
  await expect(page.getByText("Content verified", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("row").filter({ hasText: "Release restore" })).toContainText(
    "failed",
  );
});

test("local AI insight is opt-in and displays only bounded advisory evidence", async ({
  page,
  request,
}) => {
  const system = await (await request.get("/api/retention/system-status")).json();
  await page.route("**/api/retention/insights", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postData()).toBeNull();
    await route.fulfill({ json: readyInsight(system) });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Generate insight" }).click();
  await expect(page.getByRole("status")).toContainText("mature rows");
  await expect(page.getByRole("status")).toContainText("Advisory only");
  await expect(page.getByRole("status")).not.toContainText("SYN-");
  await page.getByRole("link", { name: "Review cohort counts" }).click();
  await expect(page.locator("#cohort-evidence")).toBeFocused();
  await expect(page.getByRole("status")).toContainText("Advisory only");
});

test("a release changed during inference requires refresh without showing an observation", async ({
  page,
}) => {
  await page.route("**/api/retention/insights", (route) =>
    route.fulfill({
      json: { status: "unavailable", reason: "publication_changed", observations: [] },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Generate insight" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Refresh");
  await expect(page.getByText("Advisory only", { exact: false })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Inspect metrics" })).toHaveCount(0);
  await page.getByRole("button", { name: "Refresh dashboard" }).click();
  await expect(page.getByRole("button", { name: "Generate insight" })).toBeEnabled();
});

for (const [field, value] of [
  ["model_version", `synthetic-logreg-${"a".repeat(64)}`],
  ["source_release_id", `synthetic-${"b".repeat(64)}`],
  ["score_cutoff", "2026-08-31"],
]) {
  test(`System hides a local insight with a different ${field}`, async ({ page, request }) => {
    const system = await (await request.get("/api/retention/system-status")).json();
    const result = readyInsight(system);
    await page.route("**/api/retention/insights", (route) =>
      route.fulfill({ json: { ...result, [field]: value } }),
    );
    await page.goto("/");
    await page.getByRole("button", { name: "Generate insight" }).click();
    await expect(page.getByRole("main").getByRole("alert")).toContainText("Refresh");
    await expect(page.getByText(/mature rows|Suggested next check/)).toHaveCount(0);
    await page.getByRole("button", { name: "Refresh dashboard" }).click();
    await expect(page.getByRole("button", { name: "Generate insight" })).toBeEnabled();
    await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  });
}

test("the model comparison stays on the same release and takes keyboard focus", async ({
  page,
  request,
}) => {
  const system = await (await request.get("/api/retention/system-status")).json();
  const result = readyInsight(system);
  result.next_step_id = "compare_validation_and_holdout";
  result.next_step = "Compare validation selection evidence with the frozen holdout metrics.";
  await page.route("**/api/retention/insights", (route) => route.fulfill({ json: result }));
  await page.goto("/");
  await page.getByRole("button", { name: "Generate insight" }).click();
  const link = page.getByRole("link", { name: "Compare average precision" });
  await link.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("#model-evidence")).toBeFocused();
  await expect(page.getByRole("status")).toContainText("Advisory only");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("a snapshot review links to the undeclared watermark and shows no invented validation AP", async ({
  page,
  request,
}) => {
  const system = await (await request.get("/api/retention/system-status")).json();
  Object.assign(system.active_release, {
    event_release_id: null,
    source_complete_through: null,
    validation_average_precision: null,
  });
  Object.assign(system.quality_summary, {
    source_kind: "snapshot",
    source_coverage_status: "not_declared",
    source_complete_through: null,
    validation_average_precision: null,
  });
  const result = readyInsight(system);
  result.next_step_id = "confirm_source_watermark";
  result.next_step = "Confirm the next source completeness watermark before replaying events.";
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.route("**/api/retention/insights", (route) => route.fulfill({ json: result }));
  await page.goto("/");
  await expect(page.locator("#model-evidence").getByRole("definition").first()).toHaveText("N/A");
  await page.getByRole("button", { name: "Generate insight" }).click();
  await page.getByRole("link", { name: "Check source coverage" }).click();
  await expect(page.locator("#source-evidence")).toBeFocused();
  await expect(page.locator("#source-evidence")).toContainText("Watermark not declared");
});

test("refreshing System discards an in-flight insight", async ({ page, request }) => {
  const system = await (await request.get("/api/retention/system-status")).json();
  const pending = Promise.withResolvers<Route>();
  await page.route("**/api/retention/insights", (route) => pending.resolve(route));
  await page.goto("/");
  const generate = page.getByRole("button", { name: "Generate insight" });
  await generate.click();
  const delayed = await pending.promise;
  await expect(page.getByRole("status")).toContainText("Asking the local model");
  await page.getByRole("button", { name: "Refresh view" }).click();
  await expect(generate).toBeEnabled();
  await delayed.fulfill({ json: readyInsight(system) });
  await expect(page.getByText(/mature rows|Suggested next check/)).toHaveCount(0);
  await expect(generate).toBeEnabled();
});

test("local AI being unavailable leaves the System dashboard usable", async ({ page }) => {
  await page.route("**/api/retention/insights", (route) =>
    route.fulfill({
      json: {
        status: "unavailable",
        generated_at: "2026-11-20T00:00:00Z",
        model: null,
        source_release_id: null,
        model_version: null,
        score_cutoff: null,
        advisory_only: true,
        observations: [],
        next_step: null,
        reason: "runtime_unavailable",
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Generate insight" }).click();
  await expect(page.getByRole("status")).toContainText("local Ollama runtime is not responding");
  await expect(page.getByRole("heading", { name: "Data quality & model health" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Overview", exact: true })).toBeVisible();
});

test("unverified Ollama local-only mode provides safe recovery guidance", async ({ page }) => {
  await page.route("**/api/retention/insights", (route) =>
    route.fulfill({ json: { status: "unavailable", reason: "local_only_unverified" } }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Generate insight" }).click();
  await expect(page.getByRole("status")).toContainText("OLLAMA_NO_CLOUD=1");
  await expect(page.getByRole("link", { name: "Overview", exact: true })).toBeVisible();
});

test("the loopback dashboard can request an insight through the API proxy", async ({ page }) => {
  await page.goto("/");
  const result = page.waitForResponse(
    (response) =>
      response.url().endsWith("/api/retention/insights") && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Generate insight", exact: true }).click();
  const response = await result;

  expect(response.status()).toBe(200);
  await expect(response.json()).resolves.toMatchObject({
    status: "unavailable",
    reason: "unsafe_runtime_url",
  });
  await expect(page.getByRole("status")).toContainText("outside the approved local boundary");
});

test("insight proxy rejects a cross-origin request before calling the API", async ({ request }) => {
  const response = await request.post("/api/retention/insights", {
    headers: { origin: "https://untrusted.example" },
  });

  expect(response.status()).toBe(403);
  await expect(response.json()).resolves.toEqual({ detail: "Same-origin request required" });
});

test("insight proxy rejects a rebinding-style non-local Host", async ({ request }) => {
  const response = await request.post("/api/retention/insights", {
    headers: { host: "attacker.example", origin: "http://attacker.example" },
  });

  expect(response.status()).toBe(403);
  await expect(response.json()).resolves.toEqual({ detail: "Local dashboard host required" });
});

function failedAttempt(observedAt: string): SystemData["runs"][number] {
  return {
    run_id: "failed-intake",
    mode: "source-intake",
    state: "failed",
    started_at: observedAt,
    finished_at: observedAt,
    model_version: null,
    output_rows: null,
    elapsed_seconds: 0,
    error_type: "ValueError",
  };
}

test("system displays a first failed attempt before any publication", async ({ page, request }) => {
  const actual = await (await request.get("/api/retention/system-status")).json();
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({
      json: {
        ...actual,
        publication_state: "empty",
        active_release: null,
        quality_summary: null,
        scored_customers: null,
        score_cutoff: null,
        model_artifact_state: "not_published",
        source_truth: { ...actual.source_truth, label_definition: "No scored source yet." },
        message: "Run the synthetic event pipeline to publish the first release.",
        runs: [failedAttempt(actual.observed_at)],
      },
    }),
  );
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Publish the first local release" }),
  ).toBeVisible();
  const history = page.getByRole("region", { name: "System pipeline attempts" });
  await expect(history).toContainText("failed");
  await expect(history).toContainText("ValueError");
  await expect(page.getByText("No active scored source", { exact: true })).toBeVisible();
  await expect(page.getByText("Awaiting first publication", { exact: true })).toBeVisible();
  await expect(page.getByText("retentionops events", { exact: true })).toBeVisible();
  await expect(page.getByRole("table", { name: "Mature cohort denominators" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Generate insight" })).toBeDisabled();
});

test("an unverifiable publication hides metrics but keeps attempt history", async ({
  page,
  request,
}) => {
  const actual = await (await request.get("/api/retention/system-status")).json();
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({
      json: {
        ...actual,
        publication_state: "unavailable",
        active_release: null,
        quality_summary: null,
        scored_customers: null,
        score_cutoff: null,
        model_artifact_state: "unavailable",
        source_truth: { ...actual.source_truth, label_definition: "Source verification failed." },
        message: "The publication could not be verified. Inspect the local pipeline and retry.",
      },
    }),
  );
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Check the active publication" })).toBeVisible();
  await expect(page.getByText("retentionops releases", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "View attempts" }).click();
  await expect(page.locator("#pipeline-attempts")).toBeFocused();
  const metrics = page.getByRole("region", { name: "Data quality & model health" });
  await expect(metrics).toContainText("Verification failed");
  await expect(page.getByText(/No active|first (run|publication)|Release reconciled/)).toHaveCount(
    0,
  );
  await expect(page.getByRole("table", { name: "Mature cohort denominators" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Generate insight" })).toBeDisabled();
  await expect(page.getByRole("region", { name: "System pipeline attempts" })).toContainText(
    "succeeded",
  );
});

test("a failed latest attempt preserves the verified publication", async ({ page, request }) => {
  const actual = await (await request.get("/api/retention/system-status")).json();
  const runs = [failedAttempt(actual.observed_at), ...actual.runs.slice(0, 9)];
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({
      json: { ...actual, runs, active_release: { ...actual.active_release, runs } },
    }),
  );
  await page.goto("/");
  await expect(page.getByText(/latest attempt failed.*remains active/)).toBeVisible();
  await expect(page.getByText(actual.active_release.model_version, { exact: true })).toBeVisible();
  await expect(page.getByRole("table", { name: "Mature cohort denominators" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Generate insight" })).toBeEnabled();
  await expect(page.getByRole("region", { name: "System pipeline attempts" })).toContainText(
    "ValueError",
  );
});

test("a mocked running attempt is presented as a recorded state on both views", async ({
  page,
  request,
}) => {
  const actualSystem = await (await request.get("/api/retention/system-status")).json();
  const actualWorkspace = await (
    await request.get("/api/retention/workspace?limit=12&offset=0")
  ).json();
  const running = {
    run_id: "mocked-unconfirmed-attempt",
    mode: "events",
    state: "running",
    started_at: actualSystem.observed_at,
    finished_at: null,
    model_version: null,
    output_rows: null,
    elapsed_seconds: null,
    error_type: null,
  };
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({ json: { ...actualSystem, runs: [running] } }),
  );
  await page.route("**/api/retention/workspace*", (route) =>
    route.fulfill({
      json: { ...actualWorkspace, status: { ...actualWorkspace.status, runs: [running] } },
    }),
  );

  for (const [path, label] of [
    ["/", "System pipeline attempts"],
    ["/status", "Pipeline run history"],
  ]) {
    await page.goto(path);
    const history = page.getByRole("region", { name: label });
    await expect(history).toContainText("running (last recorded)");
    await expect(history).toContainText("Not recorded");
    await expect(history).not.toContainText("In progress");
    await expect(page.getByText(/does not confirm that the process is still active/)).toBeVisible();
  }
});

test("an older unfinished attempt stays inspectable after ten newer successes", async ({
  page,
  request,
}) => {
  const actual: SystemData = await (await request.get("/api/retention/system-status")).json();
  const workspace = await (await request.get("/api/retention/workspace")).json();
  const runs = Array.from({ length: 10 }, (_, index) => ({
    ...actual.runs[0],
    run_id: `completed-${index}`,
  }));
  const unfinished = {
    count: 2,
    oldest_run_id: "8e92da42-8194-4a3c-adf8-9c2cbb736de1",
    oldest_mode: "source-intake",
    oldest_started_at: "2026-10-01T00:00:00Z",
  };
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({ json: { ...actual, runs, unfinished } }),
  );
  await page.route("**/api/retention/workspace*", (route) =>
    route.fulfill({ json: { ...workspace, status: { ...workspace.status, runs, unfinished } } }),
  );
  for (const path of ["/", "/status"]) {
    await page.setViewportSize({ width: 320, height: 844 });
    await page.goto(path);
    const notice = page.locator("details.unfinished");
    await expect(notice.locator("summary")).toContainText("2 attempts have no recorded finish");
    await notice.locator("summary").press("Enter");
    await expect(notice).toContainText("Source intake");
    await expect(notice).toContainText("1 Oct 2026, 07:00 ICT");
    await expect(notice.getByText(unfinished.oldest_run_id, { exact: true })).toBeVisible();
    await expect(notice).toContainText("Check the process before retrying");
    await expect(page.locator(".run-table tbody tr")).toHaveCount(10);
    await expect(page.locator(".run-table")).not.toContainText("running");
    const table = page.locator(".run-table");
    await expect(table.getByRole("columnheader")).toHaveText(["Pipeline", "State"]);
    await expect(table.locator(".run-meta").first()).toBeVisible();
    await expect(table.locator("tbody tr").first()).toContainText("150 rows");
    const scrollArea = page.getByRole("region", {
      name: /System pipeline attempts|Pipeline run history/,
    });
    expect(await scrollArea.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  }
  await page.unroute("**/api/retention/workspace*");
  await page.getByRole("button", { name: "Refresh view" }).click();
  await expect(page.locator(".run-table tbody tr")).toHaveCount(workspace.status.runs.length);
  await expect(page.locator("details.unfinished")).toHaveCount(0);
});

test("an unfinished first attempt does not prompt a second writer", async ({ page, request }) => {
  const actual: SystemData = await (await request.get("/api/retention/system-status")).json();
  const unfinished = {
    count: 1,
    oldest_run_id: "interrupted-run",
    oldest_mode: "events",
    oldest_started_at: actual.observed_at,
  };
  const runs = [
    {
      ...failedAttempt(actual.observed_at),
      state: "running",
      run_id: unfinished.oldest_run_id,
      mode: unfinished.oldest_mode,
      finished_at: null,
      error_type: null,
      elapsed_seconds: null,
    },
  ];
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({
      json: {
        ...actual,
        publication_state: "empty",
        active_release: null,
        quality_summary: null,
        model_artifact_state: "not_published",
        runs,
        unfinished,
      },
    }),
  );
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto("/");
  await expect(page.getByText(/1 attempt has no recorded finish/)).toBeVisible();
  await expect(page.getByText("running (last recorded)")).toBeVisible();
  await expect(page.getByText("Duration not recorded")).toBeVisible();
  await expect(page.getByText("retentionops events", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("slider")).toHaveCount(0);
  await page.route("**/api/retention/workspace*", (route) =>
    route.fulfill({ status: 503, json: { detail: "No valid publication." } }),
  );
  await page.route("**/api/retention/jobs", (route) =>
    route.fulfill({ json: { publication_present: false, items: runs, unfinished } }),
  );
  await page.goto("/status");
  await page.locator("details.unfinished summary").click();
  await expect(page.getByText(unfinished.oldest_run_id, { exact: true })).toBeVisible();
});

test("system error can be retried against the actual API", async ({ page }) => {
  await page.route("**/api/retention/system-status", (route) =>
    route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Data service is unavailable." }),
    }),
  );
  await page.goto("/");
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "System status could not be loaded",
  );
  await page.unroute("**/api/retention/system-status");
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page.getByRole("heading", { name: "The active release is serving" })).toBeVisible();
});

test("system is accessible and fits a mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "The active release is serving" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
