import { expect, test } from "@playwright/test";
import type { LocalInsight, SystemData } from "../lib/data";

test("native Ollama returns a release-matched review with a local evidence link", async ({
  page,
  request,
}) => {
  test.setTimeout(70_000);
  const status = (await (await request.get("/api/retention/system-status")).json()) as SystemData;
  const quality = status.quality_summary;
  if (quality?.source_kind !== "event_derived")
    throw new Error("Expected the synthetic event fixture");
  const calls: string[] = [];
  page.on("request", (req) => {
    if (req.url().endsWith("/api/retention/insights")) calls.push(req.method());
  });
  await page.goto("/");
  const start = page.getByRole("button", { name: "Generate insight" });
  await expect(start).toBeEnabled();
  expect(calls).toEqual([]);
  const response = page.waitForResponse("**/api/retention/insights", { timeout: 55_000 });
  await start.click();
  const reply = await response;
  expect(reply.status()).toBe(200);
  expect(reply.request().postData()).toBeNull();
  expect(calls).toEqual(["POST"]);
  const result = (await reply.json()) as LocalInsight;
  expect(result.status, `Local inference failed: ${result.reason}`).toBe("ready");
  expect(result.model).toBe("qwen3:4b-instruct");
  expect(result.model_version).toBe(quality.model_version);
  expect(result.score_cutoff).toBe(quality.score_cutoff);
  expect(result.source_release_id).toBe(quality.source_release_id);
  const observations = result.observations ?? [];
  expect(observations.length).toBeGreaterThan(0);
  expect(observations.length).toBeLessThanOrEqual(2);
  expect(new Set(observations.map((o) => o.id)).size).toBe(observations.length);
  const review = page.getByRole("region", { name: "Local AI review" });
  await expect(review.getByRole("listitem")).toHaveText(observations.map((o) => o.text));
  await expect(review).toContainText("Advisory only");
  await expect(review).not.toContainText("SYN-");
  expect(["review_cohort_denominators", "compare_validation_and_holdout"]).toContain(
    result.next_step_id,
  );
  const link = review.getByRole("link");
  const target =
    result.next_step_id === "review_cohort_denominators" ? "#cohort-evidence" : "#model-evidence";
  await expect(link).toHaveAttribute("href", target);
  await link.click();
  await expect(page.locator(target)).toBeFocused();
  await expect(page.locator(target)).toBeInViewport();
  await expect(page.getByRole("button", { name: "Refresh view" })).toBeEnabled();
});
