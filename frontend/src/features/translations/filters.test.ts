import { describe, expect, it } from "vitest";
import { matches } from "./TranslationPages";
import type { TranslationIssue } from "@/types/api";

const issue = (types: string[], severity: TranslationIssue["severity"] = "high", review = false) =>
  ({ severity, review_recommended: review, metadata: { types, mismatch_type: types[0] } }) as unknown as TranslationIssue;

describe("translation filters", () => {
  it("maps UI filters to mismatch types", () => {
    expect(matches(issue(["currency"]), "numeric")).toBe(true);
    expect(matches(issue(["partial_omission"]), "missing")).toBe(true);
    expect(matches(issue(["obligation"]), "meaning")).toBe(true);
    expect(matches(issue(["omission"]), "meaning")).toBe(false);
    expect(matches(issue(["numeric"], "critical"), "critical")).toBe(true);
    expect(matches(issue(["numeric"], "high"), "critical")).toBe(false);
    expect(matches(issue(["meaning"], "low", true), "needs_review")).toBe(true);
    expect(matches(issue(["anything"]), "all")).toBe(true);
  });
});
