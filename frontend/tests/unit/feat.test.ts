import { describe, expect, it } from "vitest";
import { bnFeatureLabel } from "@/lib/feat";

describe("bnFeatureLabel", () => {
  it("labels calendar, history and agent features in Bangla", () => {
    expect(bnFeatureLabel("is_ramadan")).toBe("রমজান");
    expect(bnFeatureLabel("co_lag7_r")).toContain("ক্যাশ-আউট");
    expect(bnFeatureLabel("ci_roll7_r")).toContain("ক্যাশ-ইন");
  });
  it("returns undefined for nothing or an unknown feature, so the English label is used", () => {
    expect(bnFeatureLabel(null)).toBeUndefined();
    expect(bnFeatureLabel("no_such_feature")).toBeUndefined();
  });
});
