import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { SystemData } from "../lib/data";

const endpoint = "/api/retention/system-status";

test("the model pin survives capacity changes and opens that ranked prefix", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  const trace = data.release_lineage;
  if (!trace) throw new Error("Expected monitored events");
  const pin = `model_version=${trace.model_version}`;
  const calls: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.pathname.startsWith("/api/") || url.origin !== "http://127.0.0.1:3100")
      calls.push(url.pathname + url.search);
  });
  expect((await request.get(`${endpoint}?${pin}`)).status()).toBe(200);
  await page.goto(`/system?${pin}#queue-lineage`);
  const panel = page.getByRole("region", { name: "Published queue" });
  await expect(panel).toBeFocused();
  await expect(panel).toContainText("600 eligible");
  await expect(panel).toContainText("No producer receipt");
  await expect(panel).toContainText("On deadline");
  await panel.locator("summary").press("Enter");
  const references = panel.locator("details");
  await expect(references.getByText(trace.event_release_id, { exact: true })).toBeVisible();
  await expect(references.getByText(trace.feature_release_id, { exact: true })).toBeVisible();
  await expect(references).toContainText(`check-lineage --model-version ${trace.model_version}`);
  await expect(references).not.toContainText("--source-receipt");
  const slider = page.getByRole("slider");
  await slider.press("ArrowRight");
  await slider.press("ArrowRight");
  const risk = panel.getByRole("link", { name: "Open top 20% · 30 subscribers" });
  await expect(risk).toHaveAttribute("href", `/risk?top_pct=20&${pin}`);
  await expect(panel.getByRole("link", { name: "Pin this queue" })).toHaveAttribute(
    "href",
    `/?${pin}&depth=20#queue-lineage`,
  );
  for (const width of [1366, 912, 768, 640, 390, 320]) {
    await page.setViewportSize({ width, height: 870 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    expect(
      await panel.evaluate(
        (e) =>
          Array.from(e.querySelectorAll("td,th,dd,li")).filter(
            (row) => row.scrollWidth > row.clientWidth + 1,
          ).length,
      ),
    ).toBe(0);
    if (width === 320 || width === 1366)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  }
  expect(calls).toEqual([`${endpoint}?${pin}`]);
  await risk.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("status")).toHaveText("30 matches");
});

test("a bad model handoff never opens an unpinned replacement", async ({ page, request }) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  const pin = `model_version=${data.active_release?.model_version}`;
  const stale = `model_version=synthetic-hgb-${"f".repeat(64)}`;
  expect((await request.get(`${endpoint}?${stale}`)).status()).toBe(409);
  expect((await request.get(`${endpoint}?${pin}&${pin}`)).status()).toBe(422);
  expect((await request.get(`${endpoint}?model_version=bad`)).status()).toBe(422);
  expect((await request.get(`${endpoint}?${pin}&quality_run=${"1".repeat(64)}`)).status()).toBe(
    409,
  );
  for (const query of [
    stale,
    `${pin}&${pin}`,
    "model_version=",
    "model_version=bad",
    `${pin}&depth=13`,
    `${pin}&depth=5&depth=20`,
    `${pin}&quality_run=bad`,
  ]) {
    await page.goto(`/?${query}#queue-lineage`);
    await expect(page.getByRole("heading", { name: "Check the queue handoff" })).toBeVisible();
    await expect(page.getByRole("slider")).toHaveCount(0);
    await expect(page.locator("#quality-center")).toHaveCount(0);
  }
  await page.route(`**${endpoint}*`, (route) => route.fulfill({ json: data }));
  await page.goto(`/?${stale}`);
  await expect(page.locator('section[role="alert"]')).toContainText("Check the queue handoff");
  await page.getByRole("link", { name: "Open current System" }).click();
  await expect(page.locator("#queue-lineage")).toBeFocused();
});

test("contradictory trace is suppressed without losing the separate score review", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  const trace = data.release_lineage;
  if (!trace) throw new Error("Missing event fixture");
  await page.route(`**${endpoint}*`, (route) => route.fulfill({ json: data }));
  const panel = page.locator("#queue-lineage");
  for (const mutation of [
    { schema_version: "other" },
    { feature_rows: 601 },
    { source_customers: 149 },
    { scored_rows: 151 },
    { event_release_id: `other-${"a".repeat(64)}` },
    { publication_sha256: "0".repeat(64) },
    { transport: "full", receipt_sha256: "0".repeat(64) },
    { cutoffs: trace.cutoffs.toReversed() },
    {
      cutoffs: trace.cutoffs.map((r, i) =>
        i === 0 ? { ...r, slack_days: 2, deadline: "2026-08-01" } : r,
      ),
    },
    {
      cutoffs: trace.cutoffs.map((r, i) =>
        i === 2 ? { ...r, last_label_available_at: "2026-09-31" } : r,
      ),
    },
  ]) {
    data.release_lineage = { ...trace, ...mutation } as typeof trace;
    await page.goto("/");
    await expect(panel).toContainText("Queue lineage could not be verified");
    await expect(panel.getByRole("link")).toHaveCount(0);
    await expect(page.getByRole("slider")).toBeVisible();
  }
  data.release_lineage = trace;
  const point = data.quality_summary?.review_curve.find((row) => row.top_pct === 20);
  if (!point) throw new Error("Missing ranked point");
  point.reviewed--;
  await page.goto(`/?model_version=${trace.model_version}&depth=20`);
  await expect(page.getByRole("heading", { name: "Check the queue handoff" })).toBeVisible();
  await expect(page.getByRole("slider")).toHaveCount(0);
  await page.goto("/?depth=20");
  await expect(panel).toContainText("Queue lineage could not be verified");
  await expect(page.getByRole("slider")).toHaveCount(0);
  await expect(page.getByText(/Review counts could not be verified/)).toBeVisible();
  point.reviewed++;
  if (!data.active_release) throw new Error("Missing model");
  data.active_release.input_revisions = null;
  await page.goto(`/?model_version=${trace.model_version}`);
  await expect(page.getByRole("heading", { name: "Check the queue handoff" })).toBeVisible();
  data.release_lineage = null;
  await page.reload();
  await expect(panel).toContainText("Earlier release");
  data.active_release.event_release_id = null;
  await page.reload();
  await expect(panel).toContainText("Snapshot source");
  await expect(panel.getByRole("table")).toHaveCount(0);
});
