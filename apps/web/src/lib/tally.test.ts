import { describe, expect, it } from "vitest";

import { canCancel, freshness, isActive, tallyTone } from "./tally";

describe("freshness", () => {
  const now = new Date("2026-12-03T12:00:00Z");

  it("flags a company that never synced", () => {
    expect(freshness(undefined, now)).toEqual({ tone: "badge-danger", label: "Never synced" });
  });

  it("is green within a day and amber after", () => {
    expect(freshness("2026-12-03T11:30:00Z", now)).toEqual({ tone: "badge-ok", label: "Synced under an hour ago" });
    expect(freshness("2026-12-03T02:00:00Z", now)).toEqual({ tone: "badge-ok", label: "Synced 10 h ago" });
    expect(freshness("2026-11-30T12:00:00Z", now)).toEqual({ tone: "badge-warn", label: "Synced 3 days ago" });
  });
});

describe("sync runs", () => {
  it("can be cancelled only before the connector reports back", () => {
    expect(canCancel({ status: "queued" })).toBe(true);
    expect(canCancel({ status: "running", job_status: "leased" })).toBe(true);
    expect(canCancel({ status: "running", job_status: "completed" })).toBe(false);
    expect(canCancel({ status: "succeeded", job_status: "completed" })).toBe(false);
  });

  it("knows when a run is still moving", () => {
    expect(isActive({ status: "running" })).toBe(true);
    expect(isActive({ status: "partial" })).toBe(false);
  });

  it("colours problems red and waiting amber", () => {
    expect(tallyTone("failed")).toBe("badge-danger");
    expect(tallyTone("partial")).toBe("badge-warn");
    expect(tallyTone("succeeded")).toBe("badge-ok");
    expect(tallyTone("cancelled")).toBe("");
  });
});
