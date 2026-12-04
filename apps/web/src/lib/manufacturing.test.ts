import { describe, expect, it } from "vitest";

import { formatLimits, issueBody, issueLineProblem, manufacturingTone, materialsComplete, qcOutcomeProblem, stillToIssue, type MaterialRequirement } from "./manufacturing";

const material = (required: string, issued: string): MaterialRequirement => ({
  bom_item_id: "i",
  line_no: 1,
  input_variant_id: "v",
  sku: "TEST-RAW",
  name: "Test raw",
  required: { value: required, unit: "kg" },
  issued: { value: issued, unit: "kg" },
});

describe("stillToIssue", () => {
  it("returns what is left, never negative", () => {
    expect(stillToIssue(material("40", "15.5"))).toBe(24.5);
    expect(stillToIssue(material("40", "45"))).toBe(0);
  });
});

describe("materialsComplete", () => {
  it("needs every line to have some issue", () => {
    expect(materialsComplete({ materials: [material("5", "5"), material("2", "0")] })).toBe(false);
    expect(materialsComplete({ materials: [material("5", "1"), material("2", "2")] })).toBe(true);
    expect(materialsComplete({ materials: [] })).toBe(false);
  });
});

describe("issue lines", () => {
  it("skips blank lines and checks the rest", () => {
    expect(issueLineProblem({ bomItemId: "a", batchId: "", quantity: "" }, true)).toBeNull();
    expect(issueLineProblem({ bomItemId: "a", batchId: "", quantity: "0" }, true)).toMatch(/above zero/);
    expect(issueLineProblem({ bomItemId: "a", batchId: "", quantity: "3" }, true)).toMatch(/batch/);
    expect(issueLineProblem({ bomItemId: "a", batchId: "", quantity: "3" }, false)).toBeNull();
  });
  it("builds the request body from filled lines only", () => {
    expect(issueBody([{ bomItemId: "a", batchId: "b1", quantity: " 4 " }, { bomItemId: "c", batchId: "", quantity: "" }])).toEqual({
      lines: [{ bom_item_id: "a", batch_id: "b1", quantity: { value: "4" } }],
    });
  });
});

describe("qcOutcomeProblem", () => {
  it("flags an outcome that contradicts the limits", () => {
    expect(qcOutcomeProblem({ result_value: "6", spec_min: "5", spec_max: "7", outcome: "fail" })).toMatch(/inside/);
    expect(qcOutcomeProblem({ result_value: "8", spec_min: "5", spec_max: "7", outcome: "pass" })).toMatch(/outside/);
    expect(qcOutcomeProblem({ result_value: "8", spec_min: "", spec_max: "", outcome: "pass" })).toBeNull();
    expect(qcOutcomeProblem({ result_value: "4", spec_min: "5", spec_max: "", outcome: "fail" })).toBeNull();
  });
});

describe("labels", () => {
  it("describes limits", () => {
    expect(formatLimits({ spec_min: "5", spec_max: "7", unit: "pH" })).toBe("5–7 pH");
    expect(formatLimits({ spec_max: "2" })).toBe("at most 2");
    expect(formatLimits({})).toBe("no limits given");
  });
  it("tones statuses", () => {
    expect(manufacturingTone("completed")).toBe("badge-ok");
    expect(manufacturingTone("fail")).toBe("badge-danger");
    expect(manufacturingTone("in_progress")).toBe("badge-warn");
  });
});
