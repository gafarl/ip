# Role and permission matrix (DRAFT)

**Status: draft for GBO to confirm before pilot.** The role list is the build prompt's "suggested roles, to be confirmed by GBO" (section 7). The grants below are my proposal, seeded by migration `0003_reference_roles_permissions.py`; the CRM rows (phase 2) come from `0004_crm_slice.py` and the products and sales rows (phase 3) from `0005_sales_slice.py`, the inventory and dispatch rows (phase 4a) from `0006_inventory_dispatch.py` and the shipment, POD and claim rows (phase 4b) from `0007_shipments_delivery.py`. The table is generated from those files, so they match.

Phase 1 added module-level `*.view` permissions plus administration and audit permissions. Phase 2 added record-level CRM permissions. Phase 3 added product, pricing, quotation, order and approval permissions. Later phases add their own (create quotation, approve price, post dispatch, and so on), each with its own row here.

Scopes: every grant is held at a scope: `company` (everything), `territory` (that territory and its children), `facility`, or `assigned_records` (only leads and accounts the person owns). Out-of-scope records answer 404, so their existence is not revealed. Module code decides which records a territory- or facility-scoped grant reaches. Administration and audit permissions only count when granted company-wide.

MFA: sign-ins for `super_admin` and `finance` must carry an MFA `amr` claim (`GBO_MFA_REQUIRED_ROLES`).

## Roles

| Code | Name | Purpose |
|---|---|---|
| `super_admin` | Super Admin | System configuration and user/role administration |
| `executive` | Executive | Cross-functional dashboards and approved business records |
| `sales_manager` | Sales Manager | Sales team, customer accounts, pricing approvals |
| `sales_executive` | Sales Executive | Assigned leads, customers, quotations and orders |
| `dispatch_logistics` | Dispatch / Logistics | Dispatches, shipments, tracking, POD, claims |
| `warehouse_operator` | Warehouse Operator | Stock, batches, reservations, movements |
| `production_manager` | Production Manager | Production plans, BOMs, output batches, QC |
| `finance` | Finance | Tally sync, receivables snapshots, reconciliation |
| `agronomist` | Agronomist | Farmer cases, farms and recommendations |
| `technical_reviewer` | Technical Reviewer | Review and approve technical recommendations |
| `export_manager` | Export Manager | Export customers, orders and shipments |
| `auditor` | Auditor | Read-only audit and permitted business records |

## Grants

Rows are permissions, columns are roles. ✓ = granted.

| Permission | `super_admin` | `executive` | `sales_manager` | `sales_executive` | `dispatch_logistics` | `warehouse_operator` | `production_manager` | `finance` | `agronomist` | `technical_reviewer` | `export_manager` | `auditor` |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `command_centre.view` — Open the Command Centre module | ✓ | ✓ | ✓ |  |  |  |  | ✓ |  |  |  | ✓ |
| `crm.view` — Open the CRM & Customers module | ✓ | ✓ | ✓ | ✓ |  |  |  |  | ✓ |  | ✓ | ✓ |
| `sales.view` — Open the Sales & Orders module | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ |  |  | ✓ | ✓ |
| `products.view` — Open the Products & Pricing module | ✓ | ✓ | ✓ | ✓ |  | ✓ | ✓ |  | ✓ | ✓ | ✓ | ✓ |
| `inventory.view` — Open the Inventory module | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  | ✓ |
| `manufacturing.view` — Open the Manufacturing module | ✓ | ✓ |  |  |  |  | ✓ |  |  | ✓ |  | ✓ |
| `logistics.view` — Open the Dispatch & Logistics module | ✓ | ✓ | ✓ |  | ✓ | ✓ |  | ✓ |  |  | ✓ | ✓ |
| `finance.view` — Open the Finance & Tally module | ✓ | ✓ |  |  |  |  |  | ✓ |  |  |  | ✓ |
| `agronomy.view` — Open the Agronomy Support module | ✓ | ✓ |  |  |  |  |  |  | ✓ | ✓ |  | ✓ |
| `reports.view` — Open the Reports module | ✓ | ✓ | ✓ |  |  |  |  | ✓ |  |  |  | ✓ |
| `admin.view` — Open the Administration module | ✓ |  |  |  |  |  |  |  |  |  |  | ✓ |
| `admin.employees.read` — View employees and their role assignments | ✓ |  |  |  |  |  |  |  |  |  |  | ✓ |
| `admin.employees.manage` — Create and update employee records and identity links | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `admin.roles.read` — View roles and permissions | ✓ |  |  |  |  |  |  |  |  |  |  | ✓ |
| `admin.roles.assign` — Grant and revoke employee roles | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `audit.read` — Search the audit log | ✓ |  |  |  |  |  |  |  |  |  |  | ✓ |
| `crm.organisations.read` — View customer accounts, contacts, addresses and customer 360 | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | ✓ |  | ✓ | ✓ |
| `crm.organisations.manage` — Create and update customer accounts, contacts and addresses | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `crm.leads.read` — View leads and their activity history | ✓ | ✓ | ✓ | ✓ |  |  |  |  |  |  | ✓ | ✓ |
| `crm.leads.capture` — Capture new leads | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `crm.leads.manage` — Update lead status, priority, notes and follow-ups; log activities | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `crm.leads.assign` — Assign leads to other employees | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |
| `crm.leads.convert` — Convert qualified leads into customer accounts | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `crm.duplicates.review` — Confirm or dismiss possible duplicate matches | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |
| `crm.territories.manage` — Create sales territories | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `products.read` — View the product catalogue, variants and price lists | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `products.manage` — Create and update products, variants and categories | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `products.pricing.manage` — Create price lists and set list prices | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |
| `sales.quotations.read` — View quotations and their revisions | ✓ | ✓ | ✓ | ✓ |  |  |  | ✓ |  |  | ✓ | ✓ |
| `sales.quotations.manage` — Create, edit, submit and send quotations; record customer answers | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `sales.orders.read` — View sales orders and their status history | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ |  |  | ✓ | ✓ |
| `sales.orders.manage` — Create, confirm, hold and cancel sales orders | ✓ |  | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |
| `sales.orders.amend` — Reopen confirmed sales orders to change prices or quantities | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |
| `sales.approvals.decide` — Approve or reject discounts and prices awaiting approval | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |
| `sales.approval_policy.manage` — Change the sales approval policy | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `inventory.read` — View facilities, batches, stock levels and the stock ledger | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `inventory.facilities.manage` — Create and update facilities | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| `inventory.batches.manage` — Register batches | ✓ |  |  |  |  | ✓ | ✓ |  |  |  |  |  |
| `inventory.batches.quality` — Release, quarantine or reject batches | ✓ |  |  |  |  |  | ✓ |  |  |  |  |  |
| `inventory.stock.receive` — Record stock receipts (opening stock, goods received) | ✓ |  |  |  |  | ✓ | ✓ |  |  |  |  |  |
| `inventory.stock.transfer` — Transfer stock between facilities | ✓ |  |  |  |  | ✓ |  |  |  |  |  |  |
| `inventory.adjustments.request` — Request stock adjustments | ✓ |  |  |  |  | ✓ | ✓ |  |  |  |  |  |
| `inventory.adjustments.approve` — Approve or reject stock adjustments | ✓ |  |  |  |  |  | ✓ | ✓ |  |  |  |  |
| `logistics.dispatches.read` — View dispatches | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | ✓ |
| `logistics.dispatches.manage` — Create, progress, dispatch and cancel dispatches | ✓ |  |  |  | ✓ | ✓ |  |  |  |  |  |  |
| `logistics.shipments.read` — View shipments, tracking, delivery confirmations, proof of delivery and claims | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |   | ✓ |   |   | ✓ | ✓ |
| `logistics.shipments.manage` — Register shipments, record tracking and issues, close or cancel shipments | ✓ |   |   |   | ✓ |   |   |   |   |   |   |   |
| `logistics.customer.notify` — Send WhatsApp dispatch updates and delivery-confirmation links to customers | ✓ |   | ✓ |   | ✓ |   |   |   |   |   |   |   |
| `logistics.pod.manage` — Upload proof of delivery | ✓ |   |   |   | ✓ | ✓ |   |   |   |   |   |   |
| `logistics.pod.verify` — Verify or reject proof of delivery | ✓ |   | ✓ |   |   |   |   | ✓ |   |   |   |   |
| `logistics.claims.raise` — Raise delivery claims and add evidence | ✓ |   | ✓ |   | ✓ |   |   |   |   |   | ✓ |   |
| `logistics.claims.decide` — Review, approve, reject, settle and close delivery claims | ✓ |   | ✓ |   |   |   |   | ✓ |   |   |   |   |
| `tally.read` — View Tally sync status, ledger mappings, and imported invoices, receipts, credit notes and outstanding (company-wide only) | ✓ | ✓ |   |   |   |   |   | ✓ |   |   |   | ✓ |
| `tally.sync.request` — Request and cancel Tally synchronisation runs (company-wide only) | ✓ |   |   |   |   |   |   | ✓ |   |   |   |   |
| `tally.mapping.manage` — Confirm or change Tally ledger mappings and resolve sync errors (company-wide only) | ✓ |   |   |   |   |   |   | ✓ |   |   |   |   |
| `tally.connectors.manage` — Register Tally connectors and companies; rotate or revoke connector credentials (company-wide only) | ✓ |   |   |   |   |   |   |   |   |   |   |   |
| `manufacturing.read` — View BOMs, production orders, QC tests and batch genealogy (production orders follow facility-scoped grants) | ✓ | ✓ |   |   |   | ✓ | ✓ |   |   | ✓ |   | ✓ |
| `manufacturing.boms.manage` — Write draft BOMs and retire BOMs (company-wide only) | ✓ |   |   |   |   |   | ✓ |   |   |   |   |   |
| `manufacturing.boms.approve` — Approve BOMs written by someone else (company-wide only) | ✓ |   |   |   |   |   |   |   |   | ✓ |   |   |
| `manufacturing.production.manage` — Plan, release, issue materials to, complete and cancel production orders | ✓ |   |   |   |   |   | ✓ |   |   |   |   |   |
| `manufacturing.qc.record` — Record QC test results on batches | ✓ |   |   |   |   |   | ✓ |   |   | ✓ |   |   |
| `agronomy.read` — View farms, farmer cases and recommendations | ✓ | ✓ |   |   |   |   |   |   | ✓ | ✓ |   | ✓ |
| `agronomy.farms.manage` — Register and edit farms (company-wide only) | ✓ |   |   |   |   |   |   |   | ✓ |   |   |   |
| `agronomy.cases.manage` — Open and edit farmer cases; record follow-up and outcomes (company-wide only) | ✓ |   |   |   |   |   |   |   | ✓ |   |   |   |
| `agronomy.recommendations.write` — Write and edit pending recommendations (company-wide only) | ✓ |   |   |   |   |   |   |   | ✓ |   |   |   |
| `agronomy.recommendations.review` — Approve or reject recommendations written by someone else (company-wide only) | ✓ |   |   |   |   |   |   |   |   | ✓ |   |   |

## Questions for GBO

1. Is the role list right? Merge, split or rename any role.
2. Should `executive` see Administration (read-only)? Currently no.
3. Should `finance` see Inventory and Logistics for reconciliation? Since phase 4a `finance` opens Inventory (read-only, plus approving stock adjustments); since phase 4b it also opens Logistics to see shipments, verify proof of delivery and decide claims, but not dispatches.
4. Which roles besides `super_admin` and `finance` must use MFA?
5. Who besides `super_admin` may grant roles? Currently nobody: `admin.roles.assign` is granted only to `super_admin`. If GBO gives it to another role, that role still cannot grant or revoke `super_admin`, but could grant any other role, including ones with more access than its own. Tell us if grants should be limited further.
6. CRM grants (phase 2): do the work permissions for `sales_executive` and `export_manager` look right? Should `agronomist`, `finance` and `dispatch_logistics` see customer accounts (currently read-only on accounts, no leads)? `executive` and `auditor` currently read both leads and accounts.
7. Who may own leads and accounts? Currently anyone holding `crm.leads.manage`. Only `sales_manager` (and `super_admin`) may assign leads to others, change an account owner and review duplicates.
8. Sales grants (phase 3): `sales_manager` decides approvals, amends confirmed orders and sets list prices; `sales_executive` and `export_manager` create and progress quotations and orders but cannot approve. Nobody may approve their own request. Should `finance` also amend orders or set prices? Should anyone other than `super_admin` change the approval policy (discount threshold)?
9. Inventory and dispatch grants (phase 4a, ADR 0007): `warehouse_operator` registers batches, receives, transfers, requests adjustments and plans dispatches; `production_manager` also releases or quarantines batches and approves adjustments; `finance` approves adjustments; `dispatch_logistics` plans and progresses dispatches. Nobody approves their own adjustment. Should quality release sit with a separate QC role? Should `warehouse_operator` grants normally be limited to one facility (the API supports facility-scoped grants)? Should sales roles see stock levels (currently read-only, all facilities)?
10. Shipment, POD and claim grants (phase 4b, ADR 0008): `dispatch_logistics` registers shipments, records tracking, sends WhatsApp updates and confirmation links, uploads POD and raises claims; `warehouse_operator` uploads POD; `sales_manager` sends customer messages, verifies POD and raises and decides claims; `finance` verifies POD and decides claims; `export_manager` raises claims. Nobody verifies a POD they uploaded or decides a claim they raised. Should claim decisions above an amount need `finance` specifically? Should `sales_executive` be able to send customer messages for their own orders?
11. Tally grants (phase 5, ADR 0009): `finance` requests syncs, maps Tally ledgers to customers and resolves sync errors; `executive` and `auditor` read; only `super_admin` registers connectors and handles their credentials. All four are company-wide only. Should sales roles see their own customers' outstanding bills from Tally? Should anyone besides `super_admin` manage the connector?
12. Manufacturing grants (phase 6a, ADR 0010): `production_manager` writes BOMs, runs production orders and records QC tests; `technical_reviewer` approves BOMs and records QC tests; `super_admin` does all. A BOM is never approved by its author, and a production batch cannot be released by the person who completed its order. Release itself still uses `inventory.batches.quality` (held by `production_manager`). Should QC sit with a separate role? Should `technical_reviewer` approve BOMs, or someone else? Should `warehouse_operator` issue materials?
13. Agronomy grants (phase 6b, ADR 0011, D14 default): `agronomist` registers farms, opens and edits cases, writes recommendations and records outcomes; `technical_reviewer` approves or rejects them; `executive` and `auditor` read; `super_admin` does all. A recommendation is always pending until a different person approves it, even for `super_admin`. Who should be allowed to approve, and for which crops? Should `sales_executive` or `export_manager` see cases for their customers? Should `agronomist` see only their own assigned cases?
14. Command centre (phase 7, ADR 0012): no new permissions. `command_centre.view` opens the dashboard and `reports.view` allows CSV export, and each section or report also needs that module's `*.view` permission company-wide (a territory- or facility-scoped grant shows no totals). The second slice adds three reports (`expiring-batches` under stock, `logistics-issues` under dispatch, `qc-tests` under production) on the same rule; no permission changed. So `executive`, `auditor` and `super_admin` see everything; `sales_manager` and `finance` see sales, stock and dispatch; nobody else has the dashboard. Which roles should export, should exports need approval, and should facility managers see their own facility's figures?
