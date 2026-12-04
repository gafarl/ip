import { describe, expect, it } from "vitest";

import { NAV_ITEMS, visibleNav } from "./navigation";

describe("visibleNav", () => {
  it("shows nothing without permissions", () => {
    expect(visibleNav([])).toEqual([]);
  });

  it("shows only modules the user can open", () => {
    const keys = visibleNav(["crm.view", "sales.view"]).map((i) => i.key);
    expect(keys).toEqual(["crm", "sales"]);
  });

  it("filters admin sub-pages by their own permission", () => {
    const [admin] = visibleNav(["admin.view", "audit.read"]);
    expect(admin?.children?.map((c) => c.href)).toEqual(["/admin/audit"]);
  });

  it("lists every module from the brief exactly once", () => {
    expect(NAV_ITEMS).toHaveLength(11);
    expect(new Set(NAV_ITEMS.map((i) => i.key)).size).toBe(11);
  });

  it("marks Command Centre, CRM, sales, products, inventory, manufacturing, logistics, finance, agronomy and Administration as built", () => {
    expect(NAV_ITEMS.filter((i) => i.built).map((i) => i.key)).toEqual(["command-centre", "crm", "sales", "products", "inventory", "manufacturing", "logistics", "finance", "agronomy", "reports", "admin"]);
  });

  it("shows the Tally pages only with tally.read", () => {
    expect(visibleNav(["finance.view"])[0]?.children).toEqual([]);
    const [finance] = visibleNav(["finance.view", "tally.read"]);
    expect(finance?.href).toBe("/finance/tally");
    expect(finance?.children).toHaveLength(5);
  });

  it("shows the dispatch queue only to people who manage dispatches", () => {
    const [logistics] = visibleNav(["logistics.view", "logistics.dispatches.read"]);
    expect(logistics?.children?.map((c) => c.href)).toEqual(["/logistics/dispatches"]);
  });

  it("lands people without dispatch access on shipments", () => {
    const [logistics] = visibleNav(["logistics.view", "logistics.shipments.read"]);
    expect(logistics?.children?.map((c) => c.href)).toEqual(["/logistics/shipments", "/logistics/claims"]);
    expect(logistics?.href).toBe("/logistics/shipments");
  });

  it("shows the approvals queue only to approvers", () => {
    const [sales] = visibleNav(["sales.view", "sales.quotations.read", "sales.orders.read"]);
    expect(sales?.children?.map((c) => c.href)).toEqual(["/sales/quotations", "/sales/orders"]);
  });

  it("shows CRM sub-pages by their own permission", () => {
    const [crm] = visibleNav(["crm.view", "crm.organisations.read"]);
    expect(crm?.children?.map((c) => c.href)).toEqual(["/crm/customers"]);
  });
});
