import { describe, expect, it } from "vitest";
import bn from "@/lib/dict.bn";
import en from "@/lib/dict.en";

const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("dictionaries", () => {
  it("have the same keys", () => {
    expect(Object.keys(bn).sort()).toEqual(Object.keys(en).sort());
  });
  it("use the same {placeholders} in every entry", () => {
    const bad = Object.keys(en).filter((k) => placeholders(en[k as keyof typeof en]).join() !== placeholders(bn[k as keyof typeof bn]).join());
    expect(bad).toEqual([]);
  });
  it("have no empty entries", () => {
    expect(Object.entries(en).filter(([, v]) => !v.trim()).map(([k]) => k)).toEqual([]);
    expect(Object.entries(bn).filter(([, v]) => !v.trim()).map(([k]) => k)).toEqual([]);
  });
});
