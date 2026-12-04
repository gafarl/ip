// Role-aware navigation. Hiding a link is a convenience only — the API enforces access.

export type ModuleKey =
  | "command-centre"
  | "crm"
  | "sales"
  | "products"
  | "inventory"
  | "manufacturing"
  | "logistics"
  | "finance"
  | "agronomy"
  | "reports"
  | "admin";

export type NavItem = {
  key: ModuleKey;
  label: string;
  href: string;
  permission: string;
  /** Build phase in which the module becomes usable (docs/spec-review.md / build prompt section 13). */
  phase: number;
  built: boolean;
  children?: { label: string; href: string; permission: string }[];
};

export const NAV_ITEMS: readonly NavItem[] = [
  { key: "command-centre", label: "Command Centre", href: "/command-centre", permission: "command_centre.view", phase: 7, built: true },
  {
    key: "crm",
    label: "CRM & Customers",
    href: "/crm/leads",
    permission: "crm.view",
    phase: 2,
    built: true,
    children: [
      { label: "Leads", href: "/crm/leads", permission: "crm.leads.read" },
      { label: "Follow-ups", href: "/crm/follow-ups", permission: "crm.leads.read" },
      { label: "Customers", href: "/crm/customers", permission: "crm.organisations.read" },
    ],
  },
  {
    key: "sales",
    label: "Sales & Orders",
    href: "/sales/quotations",
    permission: "sales.view",
    phase: 3,
    built: true,
    children: [
      { label: "Quotations", href: "/sales/quotations", permission: "sales.quotations.read" },
      { label: "Orders", href: "/sales/orders", permission: "sales.orders.read" },
      { label: "Approvals", href: "/sales/approvals", permission: "sales.approvals.decide" },
    ],
  },
  {
    key: "products",
    label: "Products & Pricing",
    href: "/products/catalogue",
    permission: "products.view",
    phase: 3,
    built: true,
    children: [
      { label: "Catalogue", href: "/products/catalogue", permission: "products.read" },
      { label: "Price lists", href: "/products/price-lists", permission: "products.read" },
    ],
  },
  {
    key: "inventory",
    label: "Inventory",
    href: "/inventory/stock",
    permission: "inventory.view",
    phase: 4,
    built: true,
    children: [
      { label: "Stock", href: "/inventory/stock", permission: "inventory.read" },
      { label: "Batches", href: "/inventory/batches", permission: "inventory.read" },
      { label: "Stock ledger", href: "/inventory/movements", permission: "inventory.read" },
      { label: "Adjustments", href: "/inventory/adjustments", permission: "inventory.read" },
      { label: "Facilities", href: "/inventory/facilities", permission: "inventory.read" },
    ],
  },
  {
    key: "manufacturing",
    label: "Manufacturing",
    href: "/manufacturing/orders",
    permission: "manufacturing.view",
    phase: 6,
    built: true,
    children: [
      { label: "Production orders", href: "/manufacturing/orders", permission: "manufacturing.read" },
      { label: "Bills of materials", href: "/manufacturing/boms", permission: "manufacturing.read" },
      { label: "Batch quality", href: "/manufacturing/quality", permission: "manufacturing.read" },
    ],
  },
  {
    key: "logistics",
    label: "Dispatch & Logistics",
    href: "/logistics/dispatches",
    permission: "logistics.view",
    phase: 4,
    built: true,
    children: [
      { label: "Ready to dispatch", href: "/logistics/queue", permission: "logistics.dispatches.manage" },
      { label: "Dispatches", href: "/logistics/dispatches", permission: "logistics.dispatches.read" },
      { label: "Shipments", href: "/logistics/shipments", permission: "logistics.shipments.read" },
      { label: "Claims", href: "/logistics/claims", permission: "logistics.shipments.read" },
    ],
  },
  {
    key: "finance",
    label: "Finance & Tally",
    href: "/finance/tally",
    permission: "finance.view",
    phase: 5,
    built: true,
    children: [
      { label: "Tally sync", href: "/finance/tally", permission: "tally.read" },
      { label: "Ledger mapping", href: "/finance/ledgers", permission: "tally.read" },
      { label: "Invoices & receipts", href: "/finance/invoices", permission: "tally.read" },
      { label: "Outstanding", href: "/finance/outstanding", permission: "tally.read" },
      { label: "Dispatch check", href: "/finance/dispatch-check", permission: "tally.read" },
    ],
  },
  {
    key: "agronomy",
    label: "Agronomy Support",
    href: "/agronomy/cases",
    permission: "agronomy.view",
    phase: 6,
    built: true,
    children: [
      { label: "Farmer cases", href: "/agronomy/cases", permission: "agronomy.read" },
      { label: "Review queue", href: "/agronomy/review", permission: "agronomy.read" },
      { label: "Farms", href: "/agronomy/farms", permission: "agronomy.read" },
    ],
  },
  { key: "reports", label: "Reports", href: "/reports", permission: "reports.view", phase: 7, built: true },
  {
    key: "admin",
    label: "Administration",
    href: "/admin/employees",
    permission: "admin.view",
    phase: 1,
    built: true,
    children: [
      { label: "Employees & roles", href: "/admin/employees", permission: "admin.employees.read" },
      { label: "Audit log", href: "/admin/audit", permission: "audit.read" },
    ],
  },
];

export function visibleNav(permissions: Iterable<string>): NavItem[] {
  const granted = new Set(permissions);
  return NAV_ITEMS.filter((item) => granted.has(item.permission)).map((item) => {
    const children = item.children?.filter((child) => granted.has(child.permission));
    // A module's landing page is its first sub-page the person can open (finance sees shipments, not dispatches).
    const href = children && children.length > 0 && !children.some((c) => c.href === item.href) ? children[0]!.href : item.href;
    return { ...item, href, children };
  });
}

export function findModule(key: string): NavItem | undefined {
  return NAV_ITEMS.find((item) => item.key === key);
}

export const PHASE_NAMES: Record<number, string> = {
  1: "Platform foundation",
  2: "CRM vertical slice",
  3: "Products and sales",
  4: "Inventory and logistics",
  5: "TallyPrime integration",
  6: "Manufacturing and agronomy",
  7: "Command centre and extensions",
};
