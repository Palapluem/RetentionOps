import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { SystemData, WorkspaceData } from "../lib/data";
import type { InputDrift } from "../lib/input-drift";

function report(data: WorkspaceData): InputDrift {
  const result = data.status.input_drift;
  if (!result) throw new Error("Expected event monitoring in the published fixture");
  return result;
}

function feeShift(data: WorkspaceData) {
  const [aug, sep] = report(data).comparisons;
  // Both months use the same 300-row reference. September moves 20% across a bin edge.
  for (const month of [aug, sep]) {
    const fee = month.features[3];
    fee.reference_counts = [150, 150, 0, 0, 0, 0];
    fee.observed_counts = month === sep ? [45, 75, 0, 0, 0, 30] : [75, 75, 0, 0, 0, 0];
    fee.distance = month === sep ? 0.2 : 0;
    fee.review = month === sep;
  }
}

test("the published input warning opens exact counts, separate from a failed label check", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const system: SystemData = await (await request.get("/api/retention/system-status")).json();
  feeShift(data);
  const failed = {
    ...system.runs[0],
    state: "failed" as const,
    error_type: "LabelEmbargoError",
    model_version: null,
    output_rows: null,
  };
  system.runs = [failed];
  data.status.runs = [failed];
  system.active_release = data.status;
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/insights")) calls.push(r.url());
  });
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/");
  await expect(page.getByRole("slider")).toBeVisible();
  await expect(page.getByText(/A label missed its monthly deadline/)).toBeVisible();
  await expect(page.getByText(/Published inputs need review for 30 Sep/)).toBeVisible();
  await page.getByRole("link", { name: "Compare input distributions" }).click();
  const panel = page.getByRole("region", { name: "Input shifts", exact: true });
  await expect(panel).toBeFocused();
  await expect(panel).toContainText("1 check needs review");
  await expect(panel).not.toContainText(/LabelEmbargoError|SYN-/);
  await expect(page.getByText(/Moving the evaluation freeze/)).toBeVisible();
  const table = panel.getByRole("table", { name: "Input shifts against training" });
  await expect(table.locator(".flagged")).toHaveText("0.200Review");
  const bucket = panel.getByRole("region", { name: "Input distribution by range" });
  await expect(bucket.getByRole("row", { name: /≥ 300/ })).toContainText("20.0%30 rows");
  const select = panel.getByRole("combobox", { name: "Compare ranges" });
  await expect(select).toHaveValue("3");
  await select.focus();
  await select.selectOption({ label: "Auto-renew enabled" });
  await expect(select).toHaveValue("4");
  await expect(bucket.getByRole("row", { name: /^On / })).toBeVisible();
  await select.press("Tab");
  await expect(bucket).toBeFocused();
  await select.selectOption("3");
  for (const width of [1280, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 840 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    expect(await bucket.evaluate((node) => node.scrollWidth - node.clientWidth)).toBe(0);
  }
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(calls).toEqual([]);
  system.publication_state = "empty";
  system.active_release = null;
  system.quality_summary = null;
  system.model_artifact_state = "not_published";
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Check label timing before publishing" }),
  ).toBeVisible();
  await expect(page.getByText(/Published inputs need review/)).toHaveCount(0);
  await expect(page.getByRole("slider")).toHaveCount(0);
});

test("a release switch cannot redirect an input warning to another comparison", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const system: SystemData = await (await request.get("/api/retention/system-status")).json();
  if (!system.quality_summary) throw new Error("Expected quality summary");
  const prior = `synthetic-logreg-${"a".repeat(64)}`;
  feeShift(data);
  data.status.model_version = prior;
  system.quality_summary.model_version = prior;
  system.active_release = data.status;
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.goto("/");
  const link = page.getByRole("link", { name: "Compare input distributions" });
  await expect(link).toHaveAttribute("href", `/status?model_version=${prior}#input-shifts`);
  const stale = page.waitForResponse(
    (r) =>
      r.url().includes(`model_version=${prior}`) && r.url().includes("/api/retention/workspace?"),
  );
  await link.click();
  expect((await stale).status()).toBe(409);
  await expect(page.getByRole("heading", { name: "Check the active release" })).toBeVisible();
  await expect(page.locator("#input-shifts")).toHaveCount(0);
  await page.goto(`/status?model_version=${prior}&model_version=${prior}#input-shifts`);
  await expect(page.getByText("Use only one model version for an input comparison.")).toBeVisible();
  await expect(page.locator("#input-shifts")).toHaveCount(0);
});

test("small months keep the volume check without implying distributions were measured", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const drift = report(data);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/status");
  const panel = page.locator("#input-shifts");
  await expect(panel).toContainText("No review threshold reached");
  await expect(
    panel.getByRole("table", { name: "Input shifts against training" }).getByRole("row"),
  ).toHaveCount(7);
  const aug = drift.comparisons[0];
  Object.assign(aug, { rows: 90, volume_change: -0.4, volume_review: true, features: [] });
  data.cohorts.items[2].eligible = 90;
  data.status.quality.eligible_rows = 540;
  await page.reload();
  await expect(panel).toContainText("-40.0% · Review");
  await expect(panel).toContainText("distributions need 100 eligible rows");
  await expect(
    panel.getByRole("table", { name: "Input shifts against training" }).getByText("Not measured"),
  ).toHaveCount(5);
  await expect(panel.getByRole("combobox")).toBeVisible();
  drift.reference[0].rows = 99;
  data.cohorts.items[0].eligible = 99;
  data.status.quality.eligible_rows = 489;
  for (const m of drift.comparisons)
    Object.assign(m, { volume_change: null, volume_review: null, features: [] });
  await page.reload();
  await expect(panel).toContainText("Insufficient rows");
  await expect(panel).not.toContainText(/No review threshold|%|Not measured/);
  await expect(panel.getByRole("combobox")).toHaveCount(0);
  data.status.input_drift = null;
  await page.reload();
  await expect(panel).toContainText("No input comparison was recorded");
  data.status.event_release_id = null;
  data.status.activity = null;
  await page.reload();
  await expect(panel).toContainText("Snapshot runs do not measure");
});

test("malformed comparisons never show a current or stale review decision", async ({
  page,
  request,
}) => {
  const fixture: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  feeShift(fixture);
  let data = structuredClone(fixture);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/status");
  const panel = page.locator("#input-shifts");
  await expect(panel).toContainText("1 check needs review");
  for (const fault of [
    "policy",
    "support",
    "cutoff",
    "count",
    "distance",
    "review",
    "edge",
    "volume",
    "order",
    "different-reference",
    "wrong-source",
    "missing",
  ]) {
    data = structuredClone(fixture);
    const drift = report(data);
    const month = drift.comparisons[1];
    const fee = month.features[3];
    if (fault === "policy") Object.assign(drift, { review_percent: 19 });
    if (fault === "support") drift.reference[1].rows--;
    if (fault === "cutoff") drift.comparisons.reverse();
    if (fault === "count") fee.observed_counts[0]++;
    if (fault === "distance") fee.distance = 0.1999;
    if (fault === "review") fee.review = false;
    if (fault === "edge") fee.edges[0]++;
    if (fault === "volume") month.volume_review = true;
    if (fault === "order") month.features.reverse();
    if (fault === "different-reference") {
      fee.reference_counts = [90, 210, 0, 0, 0, 0]; // still has total variation 0.20
    }
    if (fault === "wrong-source") data.status.event_release_id = null;
    if (fault === "missing") month.features.pop();
    await Promise.all([
      page.waitForResponse((r) => r.url().includes("/api/retention/workspace?")),
      page.getByRole("button", { name: "Refresh view" }).click(),
    ]);
    await expect(panel.getByRole("alert"), fault).toContainText("do not reconcile");
    await expect(panel.getByRole("table")).toHaveCount(0);
    await expect(panel).not.toContainText(/needs review|No review threshold/);
  }
});
