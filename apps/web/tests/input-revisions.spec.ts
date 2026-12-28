import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { SystemData, WorkspaceData } from "../lib/data";

function changes(data: WorkspaceData) {
  const report = data.status.input_revisions;
  if (!report) throw new Error("Missing input comparison on event fixture");
  const [, , aug, sep] = report.cutoffs;
  // Two rows differ in both counts. Neither overall total changes.
  sep.changed_rows = 2;
  Object.assign(sep.active_days_30d, { added: 3, removed: 3, higher_rows: 1, lower_rows: 1 });
  Object.assign(sep.payment_failures_90d, { added: 2, removed: 2, higher_rows: 1, lower_rows: 1 });
  aug.changed_rows = 1;
  aug.payment_failures_90d.higher_rows = 1;
  aug.payment_failures_90d.added = 4;
  aug.payment_failures_90d.at_freeze += 4;
  return report;
}

test("a pinned warning reveals offsetting changes even when drift is below threshold", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const system: SystemData = await (await request.get("/api/retention/system-status")).json();
  changes(data);
  system.active_release = data.status;
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/");
  const link = page.getByRole("link", { name: "Review changes after cutoff" });
  await expect(link).toHaveAttribute(
    "href",
    `/status?model_version=${data.status.model_version}#input-revisions`,
  );
  await expect(page.getByText(/Published inputs need review/)).toHaveCount(0);
  await link.click();
  const panel = page.getByRole("region", { name: "Changes after cutoff" });
  await expect(panel).toBeFocused();
  await expect(page.locator("#input-shifts")).toContainText("No review threshold reached");
  await expect(panel.getByRole("button", { pressed: true })).toContainText("2 of 150");
  await expect(panel.getByText(/individual changes cancelled out/)).toBeVisible();
  await expect(panel.getByRole("row", { name: /Increases/ })).toContainText("+31 row+21 row");
  await expect(panel.getByRole("row", { name: /Decreases/ })).toContainText("−31 row−21 row");
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/retention/")) calls.push(r.url());
  });
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("button").first()).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(panel.getByRole("button", { pressed: true })).toContainText("1 of 150");
  await expect(panel.getByRole("table", { name: /31 Aug/ })).toContainText("+41 row");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("region", { name: "Counts by knowledge date" })).toBeFocused();
  for (const width of [1280, 920, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 850 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    expect(
      await panel.locator(".table-scroll").evaluate((e) => e.scrollWidth - e.clientWidth),
    ).toBe(0);
  }
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(calls).toEqual([]);
});

test("zero changes, older evidence and snapshot releases stay distinct", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/status");
  const panel = page.locator("#input-revisions");
  await panel.getByText(/No individual count changed across/).click();
  await expect(panel.getByRole("button")).toHaveCount(4);
  await expect(panel.getByRole("table")).toBeVisible();
  data.status.input_revisions = null;
  await page.reload();
  await expect(panel).toContainText("older release");
  await expect(panel.getByRole("table")).toHaveCount(0);
  data.status.event_release_id = null;
  data.status.input_drift = null;
  data.status.activity = null;
  await page.reload();
  await expect(page.locator("#input-shifts")).toContainText("Snapshot runs");
  await expect(panel).toHaveCount(0);
});

test("discard stale or contradictory changes on refresh and release switch", async ({
  page,
  request,
}) => {
  const raw: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  let data = structuredClone(raw);
  changes(data);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto("/status");
  const panel = page.locator("#input-revisions");
  await expect(panel.getByRole("table")).toBeVisible();
  for (const issue of [
    "schema",
    "scope",
    "duplicate",
    "eligible",
    "union",
    "direction",
    "negative",
    "wrong-total",
    "unbounded",
    "type",
    "absent",
  ]) {
    data = structuredClone(raw);
    const report = changes(data);
    const month = report.cutoffs[3];
    const days = month.active_days_30d;
    if (issue === "schema") Object.assign(report, { schema_version: "obsolete" });
    if (issue === "scope") report.freeze = "2026-10-30";
    if (issue === "duplicate") report.cutoffs[0] = month;
    if (issue === "eligible") month.eligible--;
    if (issue === "union") month.changed_rows = 1;
    if (issue === "direction") days.higher_rows = 0;
    if (issue === "negative") days.removed = -1;
    if (issue === "wrong-total") {
      days.at_cutoff++;
      days.at_freeze++;
    }
    if (issue === "unbounded") {
      days.added = 31;
      days.removed = 31;
    }
    if (issue === "type") Object.assign(days, { higher_rows: true });
    if (issue === "absent") Object.assign(month, { active_days_30d: null });
    await Promise.all([
      page.waitForResponse((r) => r.url().includes("/api/retention/workspace?")),
      page.getByRole("button", { name: "Refresh view" }).click(),
    ]);
    await expect(panel.getByRole("alert"), issue).toContainText("do not reconcile");
    await expect(panel.getByRole("table")).toHaveCount(0);
    await expect(panel.getByRole("button")).toHaveCount(0);
  }
  await page.unroute("**/api/retention/workspace*");
  const stale = `synthetic-logreg-${"d".repeat(64)}`;
  await page.goto(`/status?model_version=${stale}#input-revisions`);
  await expect(page.getByRole("heading", { name: "Check the active release" })).toBeVisible();
  await expect(panel).toHaveCount(0);
});
