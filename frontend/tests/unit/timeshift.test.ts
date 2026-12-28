import { afterEach, describe, expect, it, vi } from "vitest";

const load = async (now: string) => {
  vi.resetModules();
  vi.useFakeTimers();
  vi.setSystemTime(new Date(now));
  return import("@/lib/timeshift");
};
afterEach(() => vi.useRealTimers());

describe("timeshift", () => {
  it("shifts by whole weeks so weekdays stay correct", async () => {
    const t = await load("2026-12-29T10:00:00Z");
    expect(t.SHIFT_DAYS % 7).toBe(0);
    const d = "2025-09-01";                                   // a Monday in the data
    expect(new Date(`${t.shown(d)}T00:00:00Z`).getUTCDay()).toBe(new Date(`${d}T00:00:00Z`).getUTCDay());
  });
  it("lands the simulation start within half a week of today", async () => {
    const t = await load("2026-12-29T10:00:00Z");
    const gap = Math.abs(new Date(`${t.shown("2025-09-01")}T00:00:00Z`).getTime() - Date.parse("2026-12-29T00:00:00Z")) / 86_400_000;
    expect(gap).toBeLessThanOrEqual(3.5);
  });
  it("round-trips and leaves invalid input alone", async () => {
    const t = await load("2026-03-15T00:00:00Z");
    for (const d of ["2025-01-28", "2025-09-01", "2025-12-31"]) expect(t.toData(t.shown(d))).toBe(d);
    expect(t.shown("not-a-date")).toBe("not-a-date");
  });
});
