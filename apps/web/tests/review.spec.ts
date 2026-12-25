import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { SystemData, WorkspaceData } from "../lib/data";

test("capacity changes the historical counts, deep link and exact paginated queue", async ({
  page,
  request,
}) => {
  const system: SystemData = await (await request.get("/api/retention/system-status")).json();
  const quality = system.quality_summary;
  if (!quality) throw new Error("Missing test publication");
  const all: WorkspaceData = await (await request.get("/api/retention/workspace?limit=100")).json();
  const expected = quality.review_curve.find((point) => point.top_pct === 20);
  if (!expected) throw new Error("Missing review point");
  const calls: string[] = [];
  page.on("request", (req) => {
    if (req.url().endsWith("/insights")) calls.push(req.method());
  });
  await page.goto("/");
  const slider = page.getByRole("slider", { name: /Review capacity/ });
  await expect(slider).toHaveValue("10");
  await slider.press("ArrowRight");
  await expect(slider).toHaveValue("15");
  await slider.press("ArrowRight");
  await expect(page).toHaveURL(/depth=20/);
  await page.reload();
  await expect(slider).toHaveValue("20");
  const curve = page.getByRole("region", { name: "Churn capture" });
  await expect(curve).toContainText(`${expected.captured} of ${quality.test_churned}`);
  await expect(curve).toContainText("Random selection: 20.0%");
  await expect(curve).toContainText(
    `${((expected.captured * 100) / expected.reviewed).toFixed(1)}%`,
  );
  const review = curve.getByRole("link", { name: `Review ${expected.reviewed} subscribers` });
  await expect(review).toHaveAttribute(
    "href",
    `/risk?top_pct=20&model_version=${quality.model_version}`,
  );
  await review.click();
  await expect(page.getByRole("status")).toHaveText(`${expected.reviewed} matches`);
  const rows = page.locator("tbody .customer-link");
  const ids = all.risk.items.slice(0, expected.reviewed).map((row) => row.customer_id);
  await expect(rows).toHaveText(ids.slice(0, 12));
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(rows).toHaveText(ids.slice(12, 24));
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(rows).toHaveText(ids.slice(24));
  await expect(page.getByRole("button", { name: "Next page" })).toBeDisabled();
  await page.getByLabel("Subscriber ID").fill(all.risk.items[expected.reviewed].customer_id);
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(
    page.getByRole("heading", { name: "No subscribers match these filters" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByRole("status")).toHaveText(`${expected.reviewed} matches`);
  await page.getByRole("link", { name: "Show all subscribers" }).click();
  await expect(page.getByRole("status")).toHaveText(`${quality.test_cohort_rows} matches`);
  await expect(page).toHaveURL(`/risk?model_version=${quality.model_version}`);
  await page.goBack();
  await expect(page.getByRole("status")).toHaveText(`${expected.reviewed} matches`);
  expect(calls).toEqual([]);
});

test("invalid subscriber search cannot silently broaden the selected queue", async ({ page }) => {
  await page.goto("/overview");
  await page.getByRole("link", { name: "Review top 10%" }).click();
  const input = page.getByLabel("Subscriber ID", { exact: true });
  await input.fill("SYN-00001");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(/&search=SYN-00001$/);
  await input.fill("SYN-00001?");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(input).toBeFocused();
  expect(await input.evaluate((el: HTMLInputElement) => el.validity.patternMismatch)).toBe(true);
  await expect(page).toHaveURL(/&search=SYN-00001$/);
});

test("keyboard paging resumes at the first new subscriber on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto("/?depth=20");
  await page.getByRole("link", { name: /Review .* subscribers/ }).click();
  await page.getByRole("button", { name: "Next page" }).press("Enter");
  await expect(page).toHaveURL(/&page=2$/);
  await expect(page.locator(".customer-link").first()).toBeFocused();
  await expect(page.locator(".customer-link").first()).toBeInViewport({ ratio: 1 });
});

test("two rapid capacity increments are not lost while the URL updates", async ({ page }) => {
  await page.goto("/");
  const slider = page.getByRole("slider");
  await expect(slider).toHaveValue("10");
  await slider.evaluate((input: HTMLInputElement) => {
    for (let i = 0; i < 2; i++) {
      input.stepUp();
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
  await expect(slider).toHaveValue("20");
  await expect(page).toHaveURL(/depth=20/);
});

test("a successful response for a different ranking does not show any scores", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  await page.route("**/api/retention/workspace*", (route) => route.fulfill({ json: data }));
  await page.goto(`/risk?top_pct=5&model_version=synthetic-logreg-${"a".repeat(64)}`);
  await expect(page.getByRole("main").getByRole("alert")).toContainText("does not match");
  await expect(page.locator(".customer-link")).toHaveCount(0);
});

test("ambiguous review links never select the first or last ranking", async ({ page, request }) => {
  const { risk }: WorkspaceData = await (await request.get("/api/retention/workspace")).json();
  const pinned = `top_pct=10&model_version=${risk.model_version}`;
  for (const suffix of [
    "top_pct=20",
    "model_version=bad",
    "band=high&band=low",
    "auto_renew=0&auto_renew=1",
    "page=1&page=2",
    "search=SYN&search=000",
  ]) {
    await page.goto(`/risk?${pinned}&${suffix}`);
    await expect(page.getByRole("main").getByRole("alert")).toContainText(
      "Choose a new review queue",
    );
    await expect(page.locator(".customer-link")).toHaveCount(0);
  }
});

test("proxy rejects filters that do not apply to the requested resource", async ({ request }) => {
  for (const path of ["overview?limit=1", "customers/SYN-00001?top_pct=10", "jobs?band=low"]) {
    expect((await request.get(`/api/retention/${path}`)).status()).toBe(400);
  }
});

test("a stale or incomplete queue never falls through to all subscribers", async ({ page }) => {
  for (const query of [
    `top_pct=10&model_version=synthetic-logreg-${"f".repeat(64)}`,
    "top_pct=10",
    "top_pct=16&model_version=bad",
    "model_version=bad",
  ]) {
    await page.goto(`/risk?${query}`);
    const alert = page.getByRole("main").getByRole("alert");
    await expect(alert).toContainText("Choose a new review queue");
    await expect(page.locator(".customer-link")).toHaveCount(0);
    await alert.getByRole("link", { name: "Return to retention review" }).click();
    await expect(page.getByRole("slider")).toHaveValue("10");
  }
});

test("keyboard review stays on the ranked release, restores focus and rejects a mismatched reply", async ({
  page,
  request,
}) => {
  const data: WorkspaceData = await (await request.get("/api/retention/workspace?limit=12")).json();
  const [first, second, third] = data.risk.items;
  const versions: string[] = [];
  await page.route("**/api/retention/customers/*", async (route) => {
    const url = new URL(route.request().url());
    versions.push(url.searchParams.get("model_version") ?? "");
    if (url.pathname.endsWith(third.customer_id)) {
      const reply = await route.fetch();
      await route.fulfill({ json: { ...(await reply.json()), customer_id: first.customer_id } });
    } else await route.continue();
  });
  await page.goto("/risk");
  await page.getByRole("button", { name: first.customer_id }).press("Enter");
  const dialog = page.getByRole("dialog");
  const next = dialog.getByRole("button", { name: "Next subscriber" });
  await expect(dialog.locator(".detail-id")).toHaveText(first.customer_id);
  await expect(dialog.getByRole("button", { name: "Previous subscriber" })).toBeDisabled();
  await next.press("Enter");
  await expect(dialog.locator(".detail-id")).toHaveText(second.customer_id);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await next.press("Enter");
  await expect(dialog.getByRole("alert")).toContainText("do not match");
  await expect(dialog.getByText("Observed inputs")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Previous subscriber" }).click();
  await expect(dialog.locator(".detail-id")).toHaveText(second.customer_id);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: second.customer_id })).toBeFocused();
  expect(versions).toEqual(Array(4).fill(data.overview.model_version));
});

test("review and subscriber context fit phones and tablets without horizontal scrolling", async ({
  page,
}) => {
  for (const width of [320, 390, 768, 1024, 1280]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    const slider = page.getByRole("slider");
    await expect(slider).toBeVisible();
    await slider.press("End");
    await expect(slider).toHaveValue("100");
    await expect(page.getByRole("link", { name: /Review .* subscribers/ })).toBeInViewport({
      ratio: 1,
    });
    await slider.press("Home");
    await expect(slider).toHaveValue("5");
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    if (width > 390) continue;
    await page.getByRole("link", { name: /Review .* subscribers/ }).click();
    const region = page.getByRole("region", { name: "Ranked subscriber table" });
    await expect(region.locator(".mobile-inputs").first()).toContainText(/Failed payments/);
    expect(await region.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    await region.getByRole("button").first().click();
    await expect(page.getByRole("dialog").getByText("Observed inputs")).toBeVisible();
    expect(await page.getByRole("dialog").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(
      0,
    );
    await page.keyboard.press("Escape");
    await page.goBack();
    await expect(slider).toHaveValue("5");
  }
});
