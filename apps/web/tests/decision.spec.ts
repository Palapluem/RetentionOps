import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { Customer, SystemData, WorkspaceData } from "../lib/data";

const money = (value: number) =>
  value.toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

test("scenario recomputes all 20 prefixes locally and follows the chosen ranking", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (
    await request.get("/api/retention/workspace?limit=100")
  ).json();
  const next: WorkspaceData = await (
    await request.get("/api/retention/workspace?limit=100&offset=100")
  ).json();
  expect(data.risk.model_version).toBe(next.risk.model_version);
  const all = [...data.risk.items, ...next.risk.items];
  await page.goto("/overview");
  const region = page.getByRole("region", { name: "Campaign simulator" });
  const slider = region.getByRole("slider");
  await expect(slider).toHaveValue("10");
  const requests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/retention/")) requests.push(request.url());
  });
  await slider.press("ArrowRight");
  await slider.press("ArrowRight");
  await region.getByLabel("Churn prevented (%)").fill("25");
  await region.getByLabel("Gross margin (%)").fill("80");
  await region.getByLabel("Cost per contact").fill("3.25");
  await region.getByLabel("Fixed cost").fill("10");
  await region.getByText(/Compare all group sizes/).click();
  const rows = region.locator("tbody tr");
  await expect(rows).toHaveCount(20);
  for (let i = 0; i < 20; i++) {
    const pct = (i + 1) * 5;
    const prefix = all.slice(0, Math.ceil((all.length * pct) / 100));
    const fees = prefix.reduce((sum, r) => sum + r.monthly_fee, 0);
    const weighted = prefix.reduce((sum, r) => sum + r.monthly_fee * r.churn_probability, 0);
    const cost = prefix.length * 3.25 + 10;
    const margin = weighted * 0.2;
    const net = margin - cost;
    await expect(rows.nth(i).locator("th,td")).toHaveText([
      `${pct}%`,
      String(prefix.length),
      money(fees),
      money(weighted),
      money(cost),
      money(margin),
      money(net),
      `${((100 * net) / cost).toFixed(1)}%`,
    ]);
    if (pct === 20) {
      await expect(rows.nth(i)).toHaveAttribute("aria-current", "true");
      await expect(region).toContainText(
        `Break-even: ${((100 * cost) / (weighted * 0.8)).toFixed(1)}%`,
      );
    }
  }
  expect(requests).toEqual([]);
  const link = region.getByRole("link", { name: "Open this group (30)" });
  await expect(link).toHaveAttribute(
    "href",
    `/risk?top_pct=20&model_version=${data.risk.model_version}`,
  );
  await link.click();
  await expect(page.getByRole("status")).toHaveText("30 matches");
  await expect(page.locator(".customer-link")).toHaveText(
    all.slice(0, 12).map((r) => r.customer_id),
  );
});

test("invalid, impossible and zero-spend assumptions cannot leave a stale ROI", async ({
  page,
}) => {
  await page.goto("/overview");
  const region = page.getByRole("region", { name: "Campaign simulator" });
  for (const [label, value] of [
    ["Gross margin (%)", "100.01"],
    ["Gross margin (%)", ""],
    ["Churn prevented (%)", "-2"],
    ["Fixed cost", "1e3"],
    ["Cost per contact", ".001"],
    ["Cost per contact", "10001"],
  ]) {
    const field = region.getByLabel(label);
    await field.fill(value);
    await expect(field).toHaveAttribute("aria-invalid", "true");
    await expect(region.getByRole("alert")).toContainText(label);
    await expect(region.getByText("ROI")).toHaveCount(0);
    await expect(region.getByRole("link")).toHaveCount(0);
    await field.fill("0");
  }
  await expect(region).toContainText("No spend");
  await expect(region).toContainText("Break-even: 0.0%");
  await region.getByLabel("Fixed cost").fill("20");
  await expect(region).toContainText("Break-even is not reachable");
  await expect(region).toContainText("-100.0%");
  await expect(region).not.toContainText(/Infinity|NaN/);
  await region.getByRole("slider").press("End");
  await region.getByRole("button", { name: "Reset scenario" }).click();
  await expect(region.getByRole("slider")).toHaveValue("10");
  await expect(region.getByLabel("Churn prevented (%)")).toHaveValue("15");
  await expect(region.getByLabel("Fixed cost")).toHaveValue("25");
});

test("incomplete exposures or inconsistent versions never display a campaign", async ({
  page,
  request,
}) => {
  const response: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: response }));
  response.overview.fee_exposure[3].reviewed += 1;
  await page.goto("/overview");
  const alert = page.getByRole("main").getByRole("alert");
  await expect(alert).toContainText("Campaign estimates are unavailable");
  await expect(page.getByText("ROI")).toHaveCount(0);
  response.overview.fee_exposure[3].reviewed -= 1;
  response.status.model_version = `synthetic-hgb-${"a".repeat(64)}`;
  await page.reload();
  await expect(alert).toContainText("does not match");
  await expect(page.getByRole("slider")).toHaveCount(0);
});

test("campaign results and the expanded comparison work at narrow widths with a keyboard", async ({
  page,
}) => {
  await page.goto("/overview");
  await page.getByText(/Compare all group sizes/).press("Enter");
  const table = page.getByRole("region", { name: "Campaign comparison" });
  await page.keyboard.press("Tab");
  await expect(table).toBeFocused();
  for (const width of [320, 390, 768, 1024, 1366]) {
    await page.setViewportSize({ width, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    if (width === 320) {
      await table.press("ArrowRight");
      await expect.poll(() => table.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    }
  }
});

test("activity evidence distinguishes unverified, matched, failed and older releases", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const system: SystemData = await (await request.get("/api/retention/system-status")).json();
  await page.goto("/status");
  const activity = page.getByRole("region", { name: "Activity delivery" });
  await expect(activity).toContainText("Not checked against a producer receipt");
  await expect(activity).toContainText("150 of 150");
  const magnitudes = Object.values(data.status.mean_abs_shap ?? {}).sort((a, b) => b - a);
  expect(magnitudes).toHaveLength(5);
  await expect(page.locator(".global-shap dd")).toHaveText(
    magnitudes.map((v) => `${(v * 100).toFixed(2)} pp`),
  );
  const signal = data.status.activity;
  if (!signal) throw new Error("Missing activity evidence");
  signal.delivery = "matched";
  signal.receipt_sha256 = "d".repeat(64);
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.reload();
  await expect(activity).toContainText("match the supplied producer receipt");
  await activity.getByText("Producer receipt SHA-256").click();
  await expect(activity.getByText(signal.receipt_sha256)).toBeVisible();
  data.status.activity = null;
  data.status.mean_abs_shap = null;
  await page.reload();
  await expect(activity).toContainText("not recorded");
  await expect(page.getByText("No SHAP values were recorded for this release.")).toBeVisible();
  system.runs[0].state = "failed";
  system.runs[0].error_type = "ActivityDeliveryMismatch";
  await page.route("**/api/retention/system-status", (route) => route.fulfill({ json: system }));
  await page.goto("/");
  await expect(page.getByText(/Activity delivery did not match/)).toBeVisible();
  await expect(page.getByRole("slider")).toBeVisible();
});

test("signed SHAP values follow the selected score; inconsistent contributions hide details", async ({
  page,
}) => {
  await page.goto("/risk");
  await page.locator(".customer-link").first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator(".signed dd")).toHaveCount(5);
  await expect(dialog).toContainText("8 training rows");
  await expect(dialog).toContainText("not causes");
  await page.route("**/api/retention/customers/*", async (route) => {
    const data: Customer = await (await route.fetch()).json();
    if (!data.explanation) throw new Error("Missing test explanation");
    data.explanation.contributions.monthly_fee += 0.01;
    await route.fulfill({ json: data });
  });
  await dialog.getByRole("button", { name: "Next subscriber" }).click();
  await expect(dialog.getByRole("alert")).toContainText("do not match");
  await expect(dialog.locator(".signed")).toHaveCount(0);
});
