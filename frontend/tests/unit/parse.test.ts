import { describe, expect, it } from "vitest";
import { parseAmount } from "@/lib/parse";

describe("parseAmount", () => {
  it("reads plain, separated and Bengali-digit amounts", () => {
    expect(parseAmount("45000")).toBe(45000);
    expect(parseAmount(" 1,20,000 ")).toBe(120000);
    expect(parseAmount("৳ 45,000")).toBe(45000);
    expect(parseAmount("৪৫০০০")).toBe(45000);
    expect(parseAmount("১,২০,০০০.৫")).toBe(120000.5);
    expect(parseAmount("-250")).toBe(-250);
  });
  it("rejects anything that is not a plain number", () => {
    for (const bad of ["", "abc", "12a", "1.2.3", "1e5", "--5", "৳"]) expect(parseAmount(bad)).toBeNaN();
  });
});
