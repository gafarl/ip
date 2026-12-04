import { describe, expect, it } from "vitest";

import { claimActions, confirmationBody, confirmationProblem, deliveryTone, sameOriginPath, type ConfirmLine } from "./delivery";

const lines: ConfirmLine[] = [
  { lineRef: 1, dispatched: "5", received: "5", damaged: "", reason: "" },
  { lineRef: 2, dispatched: "2", received: "2", damaged: "", reason: "" },
];

describe("confirmationProblem", () => {
  it("accepts a complete delivery in good condition", () => {
    expect(confirmationProblem("received_complete", lines, "good")).toBeNull();
  });

  it("asks for 'with a difference' when anything differs", () => {
    const short = [{ ...lines[0]!, received: "4" }, lines[1]!];
    expect(confirmationProblem("received_complete", short, "good")).toMatch(/with a difference/);
    expect(confirmationProblem("received_complete", lines, "damaged")).toMatch(/with a difference/);
    expect(confirmationProblem("received_with_discrepancy", short, "")).toBeNull();
  });

  it("rejects a difference that is not there", () => {
    expect(confirmationProblem("received_with_discrepancy", lines, "good")).toMatch(/Say which/);
  });

  it("checks quantities", () => {
    expect(confirmationProblem("received_with_discrepancy", [{ ...lines[0]!, received: "6" }], "")).toMatch(/more than was sent/);
    expect(confirmationProblem("received_with_discrepancy", [{ ...lines[0]!, received: "2", damaged: "3" }], "")).toMatch(
      /damaged cannot/,
    );
    expect(confirmationProblem("received_with_discrepancy", [{ ...lines[0]!, received: "x" }], "")).toMatch(/enter the quantity/);
    expect(confirmationProblem("not_received", lines, "")).toBeNull();
  });
});

describe("confirmationBody", () => {
  it("sends lines only for a difference", () => {
    expect(confirmationBody("received_complete", lines, { confirmer_name: " Test " })).toEqual({
      confirmer_name: "Test",
      receipt_status: "received_complete",
    });
    const body = confirmationBody("received_with_discrepancy", [{ ...lines[0]!, received: "4", damaged: "1", reason: "leak" }], {
      confirmer_name: "Test",
      condition: "damaged",
    });
    expect(body.items).toEqual([
      { line_ref: 1, received_quantity: { value: "4" }, damaged_quantity: { value: "1" }, discrepancy_reason: "leak" },
    ]);
  });
});

describe("helpers", () => {
  it("lists the next claim steps", () => {
    expect(claimActions("open")).toEqual(["review", "decide", "close"]);
    expect(claimActions("approved")).toEqual(["settle"]);
    expect(claimActions("closed")).toEqual([]);
  });

  it("keeps uploads on the same origin", () => {
    expect(sameOriginPath("http://localhost:8000/api/v1/files/x/content?expires=1&signature=s")).toBe(
      "/api/v1/files/x/content?expires=1&signature=s",
    );
  });

  it("colours statuses", () => {
    expect(deliveryTone("confirmed")).toBe("badge-ok");
    expect(deliveryTone("discrepancy")).toBe("badge-danger");
    expect(deliveryTone("requested")).toBe("badge-warn");
  });
});
