import { expect, test } from "@playwright/test";
import { resetClock, signInAs } from "./helpers";

test.beforeEach(async ({ request }) => resetClock(request));

test("agent submits a cash count and sees the reconciliation and updated forecast", async ({ page }) => {
  await signInAs(page, "A01");
  await page.goto("/agent/report");
  await expect(page.getByRole("heading", { name: "Daily cash report" })).toBeVisible();

  const amount = page.getByLabel("Cash counted (BDT)");
  await page.getByRole("button", { name: "Submit count" }).click();
  await expect(page.getByText("Enter the cash amount")).toBeVisible();          // client-side validation first

  await amount.fill("৪৫,০০০");                                                // Bengali digits are accepted
  await page.getByRole("button", { name: "Submit count" }).click();
  await expect(page.getByText("Reconciliation result")).toBeVisible();
  await expect(page.getByText("Cash count received")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Forecast updated" })).toBeVisible();

  await page.reload();                                                          // the refresh cookie keeps the session
  await expect(page).toHaveURL(/\/agent\/report/);
  await expect(page.getByRole("heading", { name: "Daily cash report" })).toBeVisible();
});

test("an agent cannot open the admin area", async ({ page }) => {
  await signInAs(page, "A01");
  await page.goto("/admin");
  await expect(page).not.toHaveURL(/\/admin(\/|$)/);
});
