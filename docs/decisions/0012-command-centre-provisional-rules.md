# ADR 0012: Command centre dashboards, reports and CSV export (phase 7, provisional)

**Status:** accepted as provisional defaults, 4 December 2026. The build prompt's exit condition for phase 7 is "management signs off KPI definitions and data freshness/reconciliation". Nobody has signed off, so every definition below is a draft for GBO to confirm or change (owner: management; spec-review "KPI definitions (Phase 7)").

## Scope of this slice

Read-only. Five dashboard sections over data that already exists, one CSV export per section, and an audit entry for every export. Nothing is written except audit rows. No migration: the permissions `command_centre.view` and `reports.view` were seeded in migration `0003`, and every section reads existing tables.

Not built: marketing and digital intelligence, export-management (international trade) workflows, AI-assisted features, scheduled or emailed reports, saved filters, charts beyond simple bars, and Tally-based figures (see below).

## How a figure is shown (build prompt K)

Every section states its **KPI definitions**, **data source**, **as-of time** and **scope** next to the numbers. The as-of time is the moment the query ran: figures are read live from the operational tables, with no cached read model, so they cannot be stale but also are not frozen for a reporting cut-off. Counts and amounts are actuals from posted records. Nothing is estimated or forecast. If a figure is not available it is left out, not zero-filled.

**Operational data only.** The dashboard does not mix in Tally-imported accounting snapshots (phase 5 is provisional, D13). Receivables, invoiced value and outstanding stay on the Finance & Tally pages, and the dashboard says so.

## Access

- The dashboard needs `command_centre.view`. Exports need `reports.view`.
- **A section is shown only to a person who holds that module's view permission company-wide:** `sales.view`, `inventory.view`, `logistics.view`, `manufacturing.view`, `agronomy.view`. A person with a narrower scope (territory, facility or assigned records) sees no aggregate for it, because a total built from records they may not open would leak them. Sections left out are named in `omitted_sections` so the page can say why.
- Under the draft role matrix this means: `executive`, `super_admin` and `auditor` see all five; `sales_manager` sees sales, stock and dispatch; `finance` sees sales, stock and dispatch.
- Export of a section needs `reports.view` **and** that section's view permission company-wide. Exports are refused (403) otherwise.
- `agronomy` figures are counts and ages only. No farmer, farm, location or advice text appears on the dashboard or in the export, because retention and consent for farmer data are undecided (ADR 0011).

## Draft KPI definitions

Period filters (`from_date`, `to_date`, inclusive) default to the last 30 days. `facility_id` narrows stock, dispatch and production.

| Section | Figure | Definition |
|---|---|---|
| Sales | Orders in period | Orders with `order_date` in the period, excluding `draft` and `cancelled`. |
| Sales | Order value | Sum of `grand_total` of those orders, per currency. Not invoiced value. |
| Sales | Awaiting approval | Orders in `pending_approval` (any date). |
| Sales | By status | Count per status of orders dated in the period (all statuses). |
| Stock | Product variants with stock | Variant and facility combinations with on-hand above zero. |
| Stock | Reserved | Sum of active reservations. |
| Stock | Batches not released | Batches whose quality status is `pending`, `quarantined` or `rejected` with stock on hand. |
| Stock | Expiring in 90 days | Batches with stock on hand and an expiry date within the next 90 days (or already past). |
| Dispatch & claims | Dispatches by status | Dispatches created in the period. |
| Dispatch & claims | Shipments late or in trouble | Shipments in `delayed` or `exception` (any date). |
| Dispatch & claims | Open claims | Claims not `approved`, `rejected` or `closed`, and their claimed amount. |
| Dispatch & claims | Open logistics issues | Issues not `resolved` or `closed`. |
| Production & QC | Orders by status | Production orders created in the period. |
| Production & QC | Completed in period | Count of orders completed in the period (quantities are not summed: units differ per product; the export lists them per order). |
| Production & QC | Batches awaiting QC | Production-made batches in `pending` quality status. |
| Production & QC | Failed QC tests | QC tests with outcome `fail` in the period. |
| Agronomy | Recommendations awaiting review | Count in `pending_review`, with the age in days of the oldest. |
| Agronomy | Cases by status | Cases not `closed`, per status. |

## CSV export

`GET /api/v1/reports/{report}/export.csv` with the same filters. Reports: `sales-orders`, `stock`, `claims`, `production`, `agronomy-review`, and (second slice) `expiring-batches`, `logistics-issues`, `qc-tests`.

- UTF-8 with a byte-order mark so spreadsheet programs open it correctly. A first line records the report name, filters and the as-of time.
- At most **5,000 rows**. If more match, the file ends with a truncation line and the response header `X-Export-Truncated: true`. Larger extracts need a decision on background jobs.
- Cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with an apostrophe so a spreadsheet does not run them as formulas.
- **Every export writes an audit entry** (`security.audit_log`, action `access`, entity `reports.exports`) with the report, the filters, the row count and whether it was truncated, in the same transaction as the response. If the audit write fails the export fails.

## Questions for GBO

Which figures does management actually watch, and are these definitions right (especially "order value" versus invoiced value)? Should the period default and fiscal-year cut-offs follow April to March? Should facility-scoped managers see their own facility's figures? Is 5,000 rows enough, or should large extracts be background jobs with a download link? Who may export, and should exports be limited to named roles or be approved? Which Tally-based figures (receivables ageing) should join the dashboard once D13 is settled, and how are they reconciled to operational totals before sign-off?

## Plan followed

1. This ADR. 2. `gbo_api/modules/reports` (service, schemas, router) plus tests for access, figures, CSV safety and audit. 3. Web: Command Centre page and Reports page with export buttons. 4. Checks, then a browser walkthrough with fictional data including a 375px width. 5. CHANGELOG, role matrix, OpenAPI changes, README status.

## Second slice (4 December 2026)

Still read-only, no migration, no new permission, and nothing that sends or reaches outside the system.

- **Three more reports**, each tied to a dashboard figure so the number can be traced to rows: `expiring-batches` (stock section; batches with stock on hand expiring within 90 days or already past; optional facility), `logistics-issues` (dispatch section; issues reported in the period with shipment, severity, status and age; no description text, which is free text), `qc-tests` (production section; tests recorded in the period with specification, result and outcome). Same access rule as before: `reports.view` plus the section's module view permission company-wide; same cap, formula-safe cells and audit entry. `GET /reports` lists only the ones the person may export.
- **Drill-down on the dashboard.** Each section card has links to the module pages behind it and a "Download CSV" button for its report with the period and facility in use. A link is shown only if the person holds that page's permission; the pages apply their own scope.
- **Facility filter and period presets** (7, 30, 90 days) on the dashboard and reports pages. The facility list is the existing `GET /facilities`; if a person may not list facilities, the filter is left out.
- **Export history needs no new endpoint.** Exports are audit rows (entity `reports.exports`), already searchable at `GET /admin/audit-events` with `audit.read`. The Reports page links to the audit log for people who hold it.

Left out on purpose: April to March fiscal-year presets (GBO has not said whether to follow them; question above), per-facility figures for facility-scoped managers, saved filters, scheduled or emailed reports, background jobs for large extracts, marketing and export-management features, AI features.
