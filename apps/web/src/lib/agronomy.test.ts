import { describe, expect, it } from "vitest";

import { NEXT_STATUSES, agronomyTone, attributeProblem, attributesBody, canReviewHere, itemSummary, reviewBlocker, splitLines } from "./agronomy";

const author = { id: "a1", full_name: "Test Author" };
const pending = { review_status: "pending_review" as const, author };

describe("review gating", () => {
  it("never offers review to the author", () => {
    expect(canReviewHere(pending, "a1", true)).toBe(false);
    expect(reviewBlocker(pending, "a1", true)).toMatch(/someone else/);
  });
  it("offers review to a different person with the permission", () => {
    expect(canReviewHere(pending, "r1", true)).toBe(true);
    expect(reviewBlocker(pending, "r1", true)).toBeNull();
  });
  it("needs the permission and a pending recommendation", () => {
    expect(canReviewHere(pending, "r1", false)).toBe(false);
    expect(reviewBlocker(pending, "r1", false)).toBe("Waiting for a reviewer.");
    expect(canReviewHere({ review_status: "approved", author }, "r1", true)).toBe(false);
    expect(reviewBlocker({ review_status: "approved", author }, "a1", true)).toBeNull();
  });
});

describe("case status moves", () => {
  it("never lets people set the system statuses by hand", () => {
    const all = Object.values(NEXT_STATUSES).flat();
    expect(all).not.toContain("assigned");
    expect(all).not.toContain("recommendation_given");
    expect(NEXT_STATUSES.closed).toEqual([]);
  });
});

describe("crop details", () => {
  it("accepts snake_case names with values and ignores blank rows", () => {
    const rows = [{ key: "soil_note", value: " placeholder " }, { key: "", value: "" }];
    expect(attributeProblem(rows)).toBeNull();
    expect(attributesBody(rows)).toEqual({ soil_note: "placeholder" });
  });
  it("explains bad rows", () => {
    expect(attributeProblem([{ key: "Bad Key", value: "x" }])).toMatch(/lower-case/);
    expect(attributeProblem([{ key: "ok_key", value: "" }])).toMatch(/Give a value/);
    expect(attributeProblem([{ key: "a", value: "1" }, { key: "a", value: "2" }])).toMatch(/twice/);
  });
});

describe("helpers", () => {
  it("summarises items and splits lines", () => {
    expect(itemSummary({ product_name: "Test product", dose: "PLACEHOLDER" })).toBe("Test product · dose: PLACEHOLDER");
    expect(itemSummary({})).toBe("—");
    expect(splitLines("a\n\n b \n")).toEqual(["a", "b"]);
  });
  it("colours statuses", () => {
    expect(agronomyTone("approved")).toBe("badge-ok");
    expect(agronomyTone("rejected")).toBe("badge-danger");
    expect(agronomyTone("pending_review")).toBe("badge-warn");
  });
});
