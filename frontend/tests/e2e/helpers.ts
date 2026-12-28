import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const API = `http://localhost:${process.env.E2E_API_PORT || 8030}`;
export const START = "2025-09-01";

/** Put the shared clock back on the start date through the API, so every test starts from the same state. */
export async function resetClock(request: APIRequestContext) {
  const r = await request.post(`${API}/auth/login`, { data: { username: "admin", password: "admin123" } });
  const token = (await r.json()).access_token as string;
  const j = await request.post(`${API}/sim/jump`, { data: { date: START }, headers: { Authorization: `Bearer ${token}` } });
  expect(j.ok()).toBeTruthy();
}

/** Sign in through the form. Fields are found by autocomplete, so this works in either language. */
export async function signInAs(page: Page, who: "admin" | "A01") {
  await page.goto("/login");
  await page.locator("input[autocomplete=username]").fill(who === "admin" ? "admin" : "A01");
  await page.locator("input[autocomplete=current-password]").fill(who === "admin" ? "admin123" : "agenta01");
  await page.locator("form button[type=submit]").click();
  await expect(page).toHaveURL(who === "admin" ? /\/admin/ : /\/agent/);
}

/** Wait until a screen has loaded: no skeletons left. (Not "network idle": the live-update stream stays open.) */
export async function settled(page: Page) {
  await page.waitForLoadState("load");
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0, { timeout: 30_000 });
  await page.waitForTimeout(300);                                // let charts finish their entry animation
}
