import { describe, expect, it } from "vitest";
import { formatBytes, statusTone } from "./format";

describe("formatBytes", () => {
  it("uses binary units", () => {
    expect(formatBytes(512, "en")).toBe("512 B");
    expect(formatBytes(1536, "en")).toBe("1.5 KB");
    expect(formatBytes(100 * 1024 * 1024, "en")).toBe("100 MB");
  });
});

describe("statusTone", () => {
  it("distinguishes ready, failed and in-progress", () => {
    expect(statusTone("READY")).toContain("emerald");
    expect(statusTone("FAILED")).toContain("red");
    expect(statusTone("EXTRACTING")).toContain("amber");
  });
});
