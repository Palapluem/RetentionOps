import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { JobPage, SystemData, WorkspaceData } from "../lib/data";

function failed(start: string): JobPage["items"][number] {
  return {
    run_id: "54e67334-8646-43e6-b6d1-c246ca36174c",
    mode: "event-source",
    started_at: start,
    finished_at: start,
    state: "failed",
    error_type: "SourceDeliveryMismatch",
    elapsed_seconds: 1,
    model_version: null,
    output_rows: null,
    source_failure: {
      source_release_id: `incoming-${"b".repeat(64)}`,
      receipt_sha256: "e".repeat(64),
      differences: [
        { feed: "subscription", reason: "payload", producer: 600, received: 600 },
        { feed: "payment_failed", reason: "keys", producer: 60, received: 60 },
        { feed: "renewal", reason: "volume", producer: 500, received: 499 },
        { feed: "cancellation", reason: "volume", producer: 0, received: 2 },
      ],
      cutoffs: [
        {
          cutoff: "2026-09-30",
          kind: "population",
          producer: { eligible: 150, active_days: 7000 },
          received: { eligible: 150, active_days: 6999 },
        },
      ],
    },
  };
}

function matched(data: WorkspaceData) {
  const { status, cohorts } = data;
  const activity = status.activity;
  if (!activity) throw new Error("Event fixture required");
  activity.delivery = "matched";
  activity.receipt_sha256 = "d".repeat(64);
  activity.cutoffs = cohorts.items.map((row) => ({
    cutoff: row.as_of_date,
    eligible: row.eligible,
    active_days: 7500,
  }));
  status.quality.input_event_revisions = 15161;
  status.quality.logical_events = 15160;
  status.source_delivery = {
    schema_version: "source-delivery-v1",
    delivery: "matched",
    receipt_sha256: "a".repeat(64),
    activity_receipt_sha256: activity.receipt_sha256,
    feeds: [
      { feed: "subscription", revisions: 600, logical_events: 600 },
      { feed: "activity", revisions: 14000, logical_events: 14000 },
      { feed: "payment_failed", revisions: 61, logical_events: 60 },
      { feed: "renewal", revisions: 500, logical_events: 500 },
      { feed: "cancellation", revisions: 0, logical_events: 0 },
    ],
  };
  return status.source_delivery;
}

test("an export mismatch identifies the failed attempt, not the active scores", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get("/api/retention/system-status")).json();
  const attempt = failed(data.observed_at);
  const failure = attempt.source_failure;
  if (!failure) throw new Error("Missing fixture");
  data.runs.unshift(attempt);
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: data }));
  await page.goto("/");
  await expect(page.getByRole("slider")).toBeVisible();
  await expect(page.getByText(/Source delivery did not match/)).toBeVisible();
  const panel = page.locator(".replay-differences");
  await expect(panel).toContainText("4 feeds differ · 1 cutoff differs");
  await expect(panel.getByText("check-source")).toBeVisible();
  await expect(panel).not.toContainText(/check-activity|SYN-/);
  await expect(panel.locator(":scope > dl > div strong")).toHaveText([
    "Same keys, different contents",
    "Different revision keys",
    "1 fewer revision",
    "2 more revisions",
    "Eligibility or exposure changed",
  ]);
  await expect(panel).toContainText("500 producer · 499 received");
  await panel.getByText("Failed attempt identifiers").press("Enter");
  await expect(panel.getByText(failure.receipt_sha256)).toBeVisible();
  for (const width of [1366, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 840 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  }
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  data.publication_state = "empty";
  data.active_release = null;
  data.quality_summary = null;
  data.model_artifact_state = "not_published";
  data.score_cutoff = null;
  data.scored_customers = null;
  data.runs = [attempt];
  failure.cutoffs = [];
  failure.differences = [failure.differences[2]];
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Check the delivery before publishing" }),
  ).toBeVisible();
  await expect(panel).toContainText("1 feed differs");
  await expect(panel).not.toContainText(/cutoff|90 days/);
  failure.differences[0].received = 500;
  await page.reload();
  await expect(page.getByText(/Source delivery did not match/)).toBeVisible();
  await expect(panel).toHaveCount(0);
});

test("active feed totals reconcile with the activity receipt and stay separate from failures", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/insights")) calls.push(r.url());
  });
  const replay = failed(data.status.trained_at);
  data.status.runs.push(replay);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/status");
  await expect(page.getByText(/No full export check recorded/)).toBeVisible();
  const summary = page.getByText("All five feeds match the producer export");
  await expect(summary).toHaveCount(0);
  const source = matched(data);
  // The same producer receipt may match one delivery and reject the next one.
  if (!replay.source_failure) throw new Error("Missing failed delivery");
  replay.source_failure.receipt_sha256 = source.receipt_sha256;
  await page.setViewportSize({ width: 320, height: 840 });
  await page.reload();
  await summary.press("Enter");
  await page.keyboard.press("Tab");
  const table = page.getByRole("region", { name: "Matched source feeds" });
  await expect(table).toBeFocused();
  await expect(table.getByRole("row", { name: "Failed payments 60 61" })).toBeVisible();
  await expect(table.getByRole("row", { name: "Cancellations 0 0" })).toBeVisible();
  await expect(
    page.locator(".hash-details.matched-cutoffs").getByText(source.receipt_sha256),
  ).toBeVisible();
  await expect(table).not.toContainText("499");
  const failure = page.locator(".replay-differences");
  await expect(failure).not.toHaveAttribute("open", "");
  await failure.getByText(/Failed replay 54e67334/).press("Enter");
  await expect(failure.getByText("1 fewer revision")).toBeVisible();
  await failure.getByText("Failed attempt identifiers").press("Enter");
  await expect(failure.getByText(source.receipt_sha256)).toBeVisible();
  await expect(failure.getByText(replay.source_failure.source_release_id)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  for (const field of ["revisions", "digest", "logical", "order", "cutoffs"]) {
    const proof = matched(data);
    if (field === "revisions") proof.feeds[2].revisions += 1;
    if (field === "digest") proof.activity_receipt_sha256 = "f".repeat(64);
    if (field === "logical") proof.feeds[1].logical_events -= 1;
    if (field === "order") proof.feeds.reverse();
    if (field === "cutoffs" && data.status.activity) data.status.activity.cutoffs = null;
    await page.reload();
    await expect(page.getByText(/Full export evidence does not reconcile/)).toBeVisible();
    await expect(summary).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Model release" })).toBeVisible();
  }
  expect(calls).toEqual([]);
});
