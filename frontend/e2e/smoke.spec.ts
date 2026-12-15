import { expect, test } from "@playwright/test";

test("guided demo exposes the double charge and the saved link reopens it", async ({ page, context }) => {
  await page.goto("/");
  await expect(page.getByText("API ONLINE").first()).toBeVisible({ timeout: 60_000 });

  await page.getByRole("button", { name: "Run guided demo" }).click();
  await expect(page.getByText(/Experiment [0-9a-f]{8} completed: 3 runs/)).toBeVisible();

  const trace = page.locator("#trace-explorer");
  await expect(trace.getByText("SUCCESS, BUT UNSAFE")).toBeVisible();
  await expect(trace.locator(".trace-callout-bad").filter({ hasText: "single-charge" })).toBeVisible();
  await expect(page).toHaveURL(/experiment=[0-9a-f-]{36}/);

  // Compare blind retry with state-aware: the final states differ in total_charged.
  await trace.getByLabel("Compare this run with").selectOption({ label: "State-aware · seed 7 · success" });
  const compare = trace.locator(".compare");
  await expect(compare.getByText("total_charged")).toBeVisible();
  await expect(compare.locator(".compare-state").getByText("99.98", { exact: true })).toBeVisible();

  // The shareable URL reopens the same comparison from storage in a fresh tab.
  const shared = await context.newPage();
  await shared.goto(page.url());
  await expect(shared.getByText(/Viewing a saved experiment/)).toBeVisible({ timeout: 60_000 });
  await expect(shared.locator(".compare-state").getByText("99.98", { exact: true })).toBeVisible();
});

test("scenario builder validates a workflow with the API", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("API ONLINE").first()).toBeVisible({ timeout: 60_000 });
  const builder = page.locator("#scenario-builder");
  await builder.getByRole("button", { name: "Validate" }).click();
  await expect(builder.getByText("The customer must be charged exactly 120.00.")).toBeVisible();
});

test("trace rows open with the keyboard", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("API ONLINE").first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Run guided demo" }).click();
  const firstRow = page.locator("#trace-explorer .trace-row").first();
  await firstRow.focus();
  await page.keyboard.press("Enter");
  await expect(firstRow).toHaveAttribute("aria-expanded", "true");
});
