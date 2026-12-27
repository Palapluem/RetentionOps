import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { JobPage, SystemData, WorkspaceData } from "../lib/data";

function failed(start: string): JobPage["items"][number] {
  return {
    run_id: "8d68c3a8-5862-463a-ab6f-70b686c51632",
    started_at: start,
    finished_at: start,
    mode: "event-source",
    state: "failed",
    error_type: "ActivityDeliveryMismatch",
    elapsed_seconds: 0,
    model_version: null,
    output_rows: null,
    activity_failure: {
      source_release_id: `incoming-${"b".repeat(64)}`,
      receipt_sha256: "d".repeat(64),
      differences: [
        {
          cutoff: "2026-06-30",
          kind: "population",
          producer: { eligible: 650, active_days: 31116 },
          received: { eligible: 649, active_days: 31054 },
        },
        {
          cutoff: "2026-07-31",
          kind: "day_total",
          producer: { eligible: 650, active_days: 31378 },
          received: { eligible: 650, active_days: 31377 },
        },
        {
          cutoff: "2026-09-30",
          kind: "day_pattern",
          producer: { eligible: 650, active_days: 31442 },
          received: { eligible: 650, active_days: 31442 },
        },
      ],
    },
  };
}

test("cutoff differences belong to a failed attempt, including before a first publication", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get("/api/retention/system-status")).json();
  const replay = failed(data.observed_at);
  data.runs.unshift(replay);
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: data }));
  await page.goto("/");
  await expect(page.getByRole("slider")).toBeVisible();
  await page.getByRole("link", { name: "View attempts" }).press("Enter");
  await expect(page.locator("#pipeline-attempts")).toBeFocused();
  const panel = page.locator(".replay-differences");
  await expect(panel).toHaveAttribute("open", "");
  await expect(panel).toContainText("3 cutoffs differ");
  await expect(page.locator(".run-table")).toContainText("Run 8d68c3a8");
  const comparisons = panel.locator(":scope > dl > div");
  await expect(comparisons).toHaveCount(3);
  await expect(comparisons.nth(0)).toContainText("1 fewer eligible subscriber");
  await expect(comparisons.nth(1)).toContainText("1 fewer active day");
  await expect(comparisons.nth(0)).toContainText(
    "Eligible subscribers: 650 producer · 649 received",
  );
  await expect(comparisons.nth(1)).toContainText("Active days: 31,378 producer · 31,377 received");
  await expect(comparisons.nth(2)).toContainText("Same total, different dates or subscribers");
  await expect(panel).not.toContainText(/Aug|SYN-/);
  await panel.getByText("Failed attempt identifiers").press("Enter");
  await expect(panel.getByText(replay.run_id, { exact: true })).toBeVisible();
  await expect(panel.getByText(`incoming-${"b".repeat(64)}`)).toBeVisible();
  for (const width of [1366, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  }
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  data.publication_state = "empty";
  data.active_release = null;
  data.quality_summary = null;
  data.score_cutoff = null;
  data.scored_customers = null;
  data.model_artifact_state = "not_published";
  if (!replay.activity_failure) throw new Error("Missing synthetic comparison");
  replay.activity_failure.differences[0].received.eligible = 650;
  replay.activity_failure.differences[1].received.active_days = 31380;
  data.runs = [replay];
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Check the delivery before publishing" }),
  ).toBeVisible();
  await expect(page.getByText("retentionops events", { exact: true })).toHaveCount(0);
  await expect(panel.getByText("check-activity")).toBeVisible();
  await expect(panel).toContainText("Eligibility or exposure changed");
  await expect(panel).toContainText("2 more active days");
  await expect(page.getByRole("slider")).toHaveCount(0);
});

test("matched cutoffs are separate from older failures and stay keyboard accessible", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const activity = data.status.activity;
  if (!activity) throw new Error("Missing activity fixture");
  activity.delivery = "matched";
  activity.receipt_sha256 = "c".repeat(64);
  activity.cutoffs = data.cohorts.items.map((row, i) => ({
    cutoff: row.as_of_date,
    eligible: row.eligible,
    active_days: 7500 + i,
  }));
  const replay = failed(data.status.trained_at);
  data.status.runs.push(replay);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/insights")) calls.push(r.url());
  });
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto("/status");
  const matched = page.getByRole("region", { name: "Activity delivery" });
  await matched.getByText("Matched activity by cutoff").press("Enter");
  await page.keyboard.press("Tab");
  const table = matched.getByRole("region", { name: "Matched activity windows" });
  await expect(table).toBeFocused();
  await expect(table.locator("tbody td:last-child")).toHaveText([
    "7,500",
    "7,501",
    "7,502",
    "7,503",
  ]);
  await expect(matched).not.toContainText(/8d68c3a8|31,442|incoming-/);
  const failure = page.locator(".replay-differences");
  await expect(failure).not.toHaveAttribute("open", "");
  await failure.getByText(/Failed replay 8d68c3a8/).press("Enter");
  await expect(failure.getByText(/31,442 producer/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  activity.cutoffs[0].eligible -= 1;
  await page.reload();
  await expect(matched.getByRole("alert")).toContainText("does not reconcile");
  await expect(matched).not.toContainText("match the supplied producer receipt");
  await expect(table).toHaveCount(0);
  await expect(failure).toHaveCount(1);
  expect(calls).toEqual([]);
});

test("invalid evidence cannot supply a cutoff or override a recorded run state", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get("/api/retention/system-status")).json();
  const replay = failed(data.observed_at);
  const detail = replay.activity_failure;
  if (!detail) throw new Error("Missing synthetic comparison");
  data.runs[0].activity_failure = detail;
  data.runs.unshift(replay);
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: data }));
  for (const bad of [
    { ...detail.differences[0], cutoff: "2026-07-31" },
    { ...detail.differences[0], cutoff: "wrong" },
    { ...detail.differences[0], kind: "day_pattern" as const },
    { ...detail.differences[0], received: { eligible: 650, active_days: -1 } },
  ]) {
    detail.differences[0] = bad;
    await page.goto("/");
    await expect(page.getByText(/Activity delivery did not match/)).toBeVisible();
    await expect(page.locator(".replay-differences")).toHaveCount(0);
    await expect(page.getByRole("slider")).toBeVisible();
  }
  data.runs.shift();
  data.runs[0].activity_failure = failed(data.observed_at).activity_failure;
  await page.reload();
  await expect(page.getByRole("slider")).toBeVisible();
  await expect(page.getByText(/Activity delivery did not match/)).toHaveCount(0);
  await expect(page.locator(".replay-differences")).toHaveCount(0);
});
