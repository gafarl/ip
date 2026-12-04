import { describe, expect, it } from "vitest";

import { DRILL_DOWN, PRESET_DAYS, defaultPeriod, filenameFrom, periodProblem, periodQuery } from "@/lib/reports";

describe("reports helpers", () => {
  it("defaults to the last 30 days ending today", () => {
    expect(defaultPeriod(new Date(2026, 11, 4))).toEqual({ from: "2026-11-04", to: "2026-12-04" });
  });
  it("rejects a reversed or empty period", () => {
    expect(periodProblem({ from: "2026-12-05", to: "2026-12-04" })).toMatch(/must not be after/);
    expect(periodProblem({ from: "", to: "2026-12-04" })).toMatch(/both dates/);
    expect(periodProblem({ from: "2026-12-04", to: "2026-12-04" })).toBeNull();
  });
  it("maps a period to the API's query names", () => {
    expect(periodQuery({ from: "2026-11-04", to: "2026-12-04" })).toEqual({ from_date: "2026-11-04", to_date: "2026-12-04" });
  });
  it("reads the file name from the response, with a fallback", () => {
    expect(filenameFrom('attachment; filename="gbo-stock-20261204-1010.csv"', "x.csv")).toBe("gbo-stock-20261204-1010.csv");
    expect(filenameFrom(null, "x.csv")).toBe("x.csv");
  });
  it("adds the facility filter only when one is chosen", () => {
    expect(periodQuery({ from: "2026-11-04", to: "2026-12-04", facility: "f-1" })).toEqual({ from_date: "2026-11-04", to_date: "2026-12-04", facility_id: "f-1" });
  });
  it("offers short presets and drill-down links for every dashboard section", () => {
    expect(defaultPeriod(new Date(2026, 11, 4), PRESET_DAYS[0])).toEqual({ from: "2026-11-27", to: "2026-12-04" });
    for (const key of ["sales", "stock", "dispatch", "production", "agronomy"]) expect(DRILL_DOWN[key]?.length).toBeGreaterThan(0);
  });
});
