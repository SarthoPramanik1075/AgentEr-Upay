import { expect, test } from "@playwright/test";
import { resetClock, signInAs } from "./helpers";

test.beforeEach(async ({ request }) => resetClock(request));

test("admin approves the optimised allocation and orders are created", async ({ page }) => {
  await signInAs(page, "admin");
  await page.goto("/admin/dispatch");
  await expect(page.getByRole("heading", { name: "Dispatch plan" })).toBeVisible();
  const approve = page.getByRole("button", { name: "Approve and create orders" });
  await expect(approve).toBeEnabled();
  await approve.click();
  await expect(page.getByText(/\d+ orders created, \d+ already existed/)).toBeVisible();
});
