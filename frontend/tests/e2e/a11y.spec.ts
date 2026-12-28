import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { resetClock, settled, signInAs } from "./helpers";

// WCAG 2.1 A and AA rules on every main screen, in English and Bangla, light and dark.
const AGENT = ["/agent", "/agent/forecast", "/agent/history", "/agent/report"];
const ADMIN = ["/admin", "/admin/agents/A01", "/admin/alerts", "/admin/dispatch", "/admin/rules", "/admin/model", "/admin/adaptive",
  "/admin/economics"];

async function scan(page: Page, path: string) {
  await page.goto(path);
  await settled(page);
  // @axe-core/playwright ships its own playwright-core typings (a newer version than the runner's); same object at runtime
  const r = await new AxeBuilder({ page: page as unknown as ConstructorParameters<typeof AxeBuilder>[0]["page"] }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    // The "upay" wordmark is a logotype in brand colours (yellow on blue, 4.14:1); WCAG 1.4.3 exempts text that is part
    // of a logo or brand name. Nothing else is excluded.
    .exclude(".wordmark-upay")
    .analyze();
  return r.violations.map((v) => `${path}: ${v.id} (${v.impact}) x${v.nodes.length}: ${v.nodes.slice(0, 4).map((n) => n.target.join(" ") +
    (v.id === "color-contrast" ? ` [${(n.any[0]?.data as { fgColor?: string; bgColor?: string; contrastRatio?: number; expectedContrastRatio?: string })?.fgColor} on ${(n.any[0]?.data as { bgColor?: string })?.bgColor} = ${(n.any[0]?.data as { contrastRatio?: number })?.contrastRatio}]` : "")).join(" | ")}`);
}

test.beforeEach(async ({ request }) => resetClock(request));

for (const [lang, theme] of [["en", "light"], ["bn", "dark"]] as const) {
  test(`login page has no WCAG A/AA violations (${lang}, ${theme})`, async ({ page }) => {
    await page.addInitScript(([l, t]) => { localStorage.setItem("upay-lang", l); localStorage.setItem("upay-theme", t); }, [lang, theme]);
    expect(await scan(page, "/login")).toEqual([]);
    await expect(page.locator("html")).toHaveAttribute("lang", lang);           // the variant really rendered
    if (theme === "dark") await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  });

  test(`agent screens have no WCAG A/AA violations (${lang}, ${theme})`, async ({ page }) => {
    await page.addInitScript(([l, t]) => { localStorage.setItem("upay-lang", l); localStorage.setItem("upay-theme", t); }, [lang, theme]);
    await signInAs(page, "A01");
    const found: string[] = [];
    for (const p of AGENT) found.push(...await scan(page, p));
    expect(found).toEqual([]);
  });

  test(`admin screens have no WCAG A/AA violations (${lang}, ${theme})`, async ({ page }) => {
    test.setTimeout(180_000);
    await page.addInitScript(([l, t]) => { localStorage.setItem("upay-lang", l); localStorage.setItem("upay-theme", t); }, [lang, theme]);
    await signInAs(page, "admin");
    const found: string[] = [];
    for (const p of ADMIN) found.push(...await scan(page, p));
    expect(found).toEqual([]);
  });
}
