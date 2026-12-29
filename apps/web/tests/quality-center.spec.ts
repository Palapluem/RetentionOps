import { createHash } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import type { SystemData } from "../lib/data";
import type { Review } from "../lib/quality";

const endpoint = "/api/retention/system-status";
const target = "2026-11-03";
const due = "2026-11-04";
const release = `example-${"1".repeat(64)}`;

function seal(r: Review) {
  // This fixture contains only simple ASCII tokens, booleans, counts and ISO dates.
  const { policy_version, freshness, checks } = r;
  const encoded = JSON.stringify({ policy_version, freshness, checks }, (_, v) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(
          Object.keys(v)
            .sort()
            .map((k) => [k, v[k]]),
        )
      : v,
  );
  r.run_id = createHash("sha256")
    .update(encoded.replaceAll(":", ": ").replaceAll(",", ", "))
    .digest("hex");
  return r;
}

function held(): Review {
  const names = ["subscription", "activity", "payment_failed", "renewal", "cancellation"] as const;
  return seal({
    policy_version: "quality-review-v1",
    run_id: "",
    action: "hold",
    findings: ["activity_behind", "renewal_unreported", "high_fee_plans", "high_payment_days"],
    quarantine_ref: release,
    freshness: {
      schema_version: "source-freshness-v1",
      source_type: "SYNTHETIC",
      source_id: "example",
      expected_through: target,
      due_on: due,
      observed_on: due,
      state: "overdue",
      delivery: {
        source_release_id: release,
        received_on: due,
        received_late_days: 0,
        complete_through: target,
        export_gap_days: 0,
        feeds: names.map((feed, i) => ({
          feed,
          revisions: [600, 13402, 397, 435, 0][i],
          last_occurred_at: i === 4 ? null : "2026-09-22",
          last_available_at: i === 4 ? null : target,
          through: i === 1 ? "2026-11-01" : i === 3 ? null : target,
          gap_days: i === 1 ? 2 : i === 3 ? null : 0,
          state: i === 1 ? "behind" : i === 3 ? "unreported" : "covered",
        })),
      },
    },
    checks: {
      outcome: "matched",
      freeze: target,
      receipt_sha256: "2".repeat(64),
      limited_support: false,
      input_shift: false,
      count_changes: false,
      signals: {
        similar_plan_groups: 0,
        high_fee_plans: 131,
        high_payment_days: 1,
        multiple_payment_days: 2,
        repeated_activity_days: 1,
      },
    },
  });
}

function absence() {
  const { freshness, policy_version } = held();
  return seal({
    policy_version,
    run_id: "",
    action: "wait",
    findings: ["pending"],
    quarantine_ref: null,
    freshness: { ...freshness, delivery: null, observed_on: target, state: "pending" },
    checks: null,
  });
}

test("a pinned delivery, a pipeline attempt and active score evidence remain separate", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  const latest = held();
  data.quality_reviews = [latest, absence()];
  const existing = data.runs[0];
  data.runs.unshift({
    ...existing,
    run_id: "intake-reference",
    mode: "source-intake",
    state: "failed",
    model_version: null,
    output_rows: null,
    error_type: "DuplicateRevisionError",
  });
  await page.route(`**${endpoint}*`, (route) => route.fulfill({ json: data }));
  const calls: string[] = [];
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.pathname.startsWith("/api/") || url.origin !== "http://127.0.0.1:3100")
      calls.push(url.pathname + url.search);
  });
  await page.goto("/");
  const link = page.getByRole("link", { name: "Review this delivery" });
  await expect(link).toHaveAttribute("href", `/?quality_run=${latest.run_id}#quality-center`);
  await link.focus();
  await page.keyboard.press("Enter");
  const panel = page.getByRole("region", { name: "Data Quality Center" });
  await expect(panel).toBeFocused();
  await expect(panel).toContainText("Hold for the feed owner");
  await expect(panel).toContainText("Full receipt matched");
  await expect(panel).toContainText("repeated event revision");
  await expect(panel.getByRole("row", { name: /Activity/ })).toContainText("2d");
  await expect(panel.getByRole("row", { name: /Renewals/ })).toContainText("UnreportedUnknown");
  await expect(panel.getByRole("row", { name: /Cancellations/ })).toContainText("Covered0");
  await expect(panel.getByRole("link", { name: "Published model evidence" })).toHaveAttribute(
    "href",
    `/status?model_version=${data.active_release?.model_version}`,
  );
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("combobox")).toBeFocused();
  // Native selects open a menu on ArrowDown on macOS. Type-ahead works on both platforms.
  await page.keyboard.press("e");
  await expect(panel).toContainText("Wait until the deadline");
  await expect(panel.getByRole("table")).toHaveCount(0);
  await panel.getByRole("combobox").selectOption("0");
  await page.keyboard.press("Tab");
  await expect(panel.getByRole("region", { name: "Delivery controls" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(panel.getByText(`Quarantine reference: ${release}`)).toBeVisible();
  for (const width of [1280, 912, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 850 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    expect(
      await panel.locator(".table-scroll").evaluate((e) => e.scrollWidth - e.clientWidth),
    ).toBe(0);
    const fees = panel.locator(".signal-counts dd").nth(1);
    await expect(fees).toHaveText("131");
    expect(
      await fees.evaluate((e) => {
        const range = document.createRange();
        range.selectNodeContents(e);
        return range.getClientRects().length;
      }),
    ).toBe(1);
    if (width === 320 || width === 1280)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  }
  expect(calls).toEqual([endpoint, `${endpoint}?quality_run=${latest.run_id}`]);
});

test("no check, an unreadable log and a covered but rejected transfer are distinct", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  const panel = page.locator("#quality-center");
  await page.route(`**${endpoint}`, (route) => route.fulfill({ json: data }));
  await page.goto("/");
  await expect(panel).toContainText("No delivery observation recorded");
  data.quality_reviews = null;
  await page.reload();
  await expect(panel.getByRole("alert")).toContainText("could not be verified");
  const rejected = held();
  const batch = rejected.freshness.delivery;
  const c = rejected.checks;
  if (!batch || !c) throw new Error("Missing fixture");
  for (const feed of batch.feeds)
    Object.assign(feed, { state: "covered", through: target, gap_days: 0 });
  rejected.freshness.state = "covered";
  rejected.action = "reject";
  rejected.findings = ["receipt_rejected", "high_fee_plans", "high_payment_days"];
  Object.assign(c, {
    outcome: "receipt_rejected",
    receipt_sha256: null,
    limited_support: null,
    input_shift: null,
    count_changes: null,
  });
  data.quality_reviews = [seal(rejected)];
  await page.reload();
  await expect(panel).toContainText("Reject this input");
  await expect(panel).toContainText("Full receipt rejected");
  await expect(panel).toContainText("Input comparisons unavailable");
  await expect(page.getByText("The active release is serving")).toBeVisible();
});

test("contradictory or unbound review data never displays a disposition", async ({
  page,
  request,
}) => {
  const data: SystemData = await (await request.get(endpoint)).json();
  await page.route(`**${endpoint}`, (route) => route.fulfill({ json: data }));
  for (const mutate of [
    (r: Review) => {
      r.run_id = "a".repeat(64);
    },
    (r: Review) => {
      r.action = "checks_met";
    },
    (r: Review) => {
      r.findings = [];
    },
    (r: Review) => {
      r.quarantine_ref = null;
    },
    (r: Review) => {
      r.freshness.observed_on = "2026-02-30";
      seal(r);
    },
    (r: Review) => {
      r.freshness.state = "covered";
      seal(r);
    },
    (r: Review) => {
      r.freshness.delivery?.feeds.reverse();
      seal(r);
    },
    (r: Review) => {
      if (r.checks) r.checks.signals.high_payment_days = 3;
      seal(r);
    },
    (r: Review) => {
      r.checks = null;
      seal(r);
    },
  ]) {
    const r = held();
    mutate(r);
    data.quality_reviews = [r];
    await page.goto("/");
    await expect(page.locator("#quality-center").getByRole("alert")).toContainText(
      "could not be verified",
    );
    await expect(page.getByRole("link", { name: "Review this delivery" })).toHaveCount(0);
  }
});

test("a superseded, missing or repeated observation pin fails closed", async ({
  page,
  request,
}) => {
  const key = held().run_id;
  expect((await request.get(`${endpoint}?quality_run=${key}`)).status()).toBe(409);
  expect((await request.get(`${endpoint}?quality_run=${key}&quality_run=${key}`)).status()).toBe(
    422,
  );
  expect((await request.get(`${endpoint}?source=example`)).status()).toBe(400);
  for (const query of [key, "bad", `${key}&quality_run=${key}`]) {
    await page.goto(`/system?quality_run=${query}#quality-center`);
    await expect(
      page.getByRole("heading", { name: "Check the delivery observation" }),
    ).toBeVisible();
    await expect(page.locator("#quality-center")).toHaveCount(0);
  }
  await page.getByRole("link", { name: "Open Data Quality Center" }).click();
  await expect(page.locator("#quality-center")).toBeFocused();
  const data: SystemData = await (await request.get(endpoint)).json();
  data.quality_reviews = [absence()];
  await page.route(`**${endpoint}*`, (route) => route.fulfill({ json: data }));
  await page.goto(`/?quality_run=${key}#quality-center`);
  await expect(page.getByRole("heading", { name: "Check the delivery observation" })).toBeVisible();
});
