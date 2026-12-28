import { expect, test } from "@playwright/test";
import { resetClock, signInAs } from "./helpers";

test.beforeEach(async ({ request }) => resetClock(request));

test("advancing the clock runs the nightly pipeline and pushes the new date to an open agent screen", async ({ page, browser }) => {
  const agentCtx = await browser.newContext();
  const agent = await agentCtx.newPage();
  await signInAs(agent, "A01");
  const agentDate = agent.getByTitle("Replay of 2025 synthetic data");
  await expect(agentDate).toContainText("Agent A01");
  const before = await agentDate.textContent();

  await signInAs(page, "admin");
  await page.getByRole("button", { name: "Advance 1 day" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Nightly pipeline for" })).toBeVisible();
  await expect(page.getByText(/16 forecasts recomputed/)).toBeVisible();

  await expect(agentDate).not.toHaveText(before ?? "");                      // server-sent event, no reload
  await agentCtx.close();
});
