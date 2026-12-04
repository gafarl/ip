import { describe, expect, it } from "vitest";

import { batchBlock, dispatchBody, dispatchLineProblem, formatQty, nextDispatchSteps, type FulfilmentLine } from "./inventory";

const line: FulfilmentLine = {
  order_item_id: "item-1",
  line_no: 1,
  product_id: "p",
  variant_id: "v",
  sku: "TEST-1L",
  batch_tracked: true,
  ordered: { value: "10", unit: "bottle" },
  in_open_dispatches: { value: "4", unit: "bottle" },
  dispatched: { value: "0", unit: "bottle" },
  remaining: { value: "6", unit: "bottle" },
};

describe("nextDispatchSteps", () => {
  it("moves forward only and allows skipping", () => {
    expect(nextDispatchSteps("planned")).toEqual(["picking", "packed", "ready", "dispatched"]);
    expect(nextDispatchSteps("ready")).toEqual(["dispatched"]);
  });
  it("offers nothing once dispatched or cancelled", () => {
    expect(nextDispatchSteps("dispatched")).toEqual([]);
    expect(nextDispatchSteps("cancelled")).toEqual([]);
  });
});

describe("dispatchLineProblem", () => {
  it("skips blank lines", () => {
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: " ", batchId: "" }, line)).toBeNull();
  });
  it("checks quantity, remaining, batch and availability", () => {
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: "-1", batchId: "b" }, line)).toMatch(/positive/);
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: "7", batchId: "b" }, line)).toMatch(/Only 6 bottle left/);
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: "2", batchId: "" }, line)).toBe("Choose a batch.");
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: "5", batchId: "b" }, line, "3")).toMatch(/Only 3 bottle available/);
    expect(dispatchLineProblem({ orderItemId: "item-1", quantity: "5.5", batchId: "b" }, line, "6")).toBeNull();
  });
});

describe("dispatchBody", () => {
  it("drops blank lines and empty optional fields", () => {
    const body = dispatchBody("o", "f", [
      { orderItemId: "a", quantity: "2", batchId: "b" },
      { orderItemId: "c", quantity: "", batchId: "" },
      { orderItemId: "d", quantity: "1", batchId: "" },
    ], { invoice_reference: " INV-1 ", notes: "" });
    expect(body).toEqual({
      order_id: "o",
      facility_id: "f",
      items: [
        { order_item_id: "a", quantity: { value: "2" }, batch_id: "b" },
        { order_item_id: "d", quantity: { value: "1" } },
      ],
      invoice_reference: "INV-1",
    });
  });
});

describe("helpers", () => {
  it("formats quantities with their unit", () => {
    expect(formatQty({ value: "1250.5", unit: "bag" })).toBe("1,250.5 bag");
    expect(formatQty(undefined)).toBe("—");
  });
  it("explains why a batch cannot be used", () => {
    expect(batchBlock({ status: "quarantined", expired: false })).toBe("Quarantined");
    expect(batchBlock({ status: "released", expired: true })).toBe("Expired");
    expect(batchBlock({ status: "released", expired: false })).toBeNull();
  });
});
