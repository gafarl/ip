# Proposed API additions and differences from the spec

The supplied `GBO_IP_API_Specification_v1.0.yaml` defines `/health`, `/ready` and `/admin/audit-events`, which are implemented as specified and checked against the spec's schemas by `apps/api/tests/test_contract.py`.

Phase 1 also needs identity and administration endpoints that the spec does not define. They are implemented as **proposals** and listed here so GBO can accept, change or reject them before they are merged into the spec. The contract test fails if any route outside the spec plus this list is added.

All endpoints sit under `/api/v1`, return the spec's error envelope (`code`, `message`, `request_id`, `details`, `field_errors`) and echo `X-Request-ID`. The full generated schema is at `/api/v1/openapi.json` when `GBO_ENV` is not `production`.

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/me` | signed in | Current employee, role assignments with scopes, and effective permissions. The web app builds its navigation from this. |
| GET | `/admin/roles` | `admin.roles.read` | Roles with their permission codes. |
| GET | `/admin/employees` | `admin.employees.read` | Query `q` (name, code, email), `status`, `page`, `page_size`. |
| POST | `/admin/employees` | `admin.employees.manage` | Requires `Idempotency-Key`. Optional `idp_issuer` + `idp_subject` link the record to the identity provider. 409 `DUPLICATE_EMPLOYEE`. |
| GET | `/admin/employees/{employee_id}` | `admin.employees.read` | Returns an `ETag` carrying `row_version`. |
| PATCH | `/admin/employees/{employee_id}` | `admin.employees.manage` | Requires `If-Match`; 412 on a stale version. 409 `SELF_DEACTIVATION` (nobody can deactivate themselves). |
| POST | `/admin/employees/{employee_id}/role-assignments` | `admin.roles.assign` | Body `role_code`, `scope_type` (`company`, `assigned_records`, `territory`, `department`, `facility`), `scope_id` (required for territory, department and facility). Requires `Idempotency-Key`. 403 `PRIVILEGE_ESCALATION` when a non-Super-Admin grants `super_admin`; 409 `DUPLICATE_GRANT`. |
| GET | `/admin/scope-targets` | `admin.employees.read` | Departments, territories (with `parent_id` and type) and facilities that a role grant can be limited to. Feeds the scope picker and labels existing grants. |
| DELETE | `/admin/employees/{employee_id}/role-assignments/{assignment_id}` | `admin.roles.assign` | 204. 409 `LAST_SUPER_ADMIN` when revoking the last active company-wide Super Admin; 403 `PRIVILEGE_ESCALATION` when a non-Super-Admin revokes `super_admin`. |

Administration and audit permissions only count when held company-wide.

Every write and every denied sign-in (unmapped identity, inactive employee, missing MFA) is recorded in `security.audit_log`.

## Phase 2: CRM

### Implemented from the spec

`GET/POST /organisations`, `GET/PATCH /organisations/{id}`, `GET/POST /organisations/{id}/contacts`, `GET/POST /leads`, `GET/PATCH /leads/{id}`, `GET/POST /leads/{id}/activities` and `POST /leads/{id}/convert`. `test_contract.py` checks that responses validate against the spec's `Organisation`, `OrganisationPage`, `Contact`, `ContactList`, `LeadCaptureResult`, `Lead`, `LeadPage`, `Activity`, `ActivityList` and `LeadConvertResult` schemas.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/lead-sources` | `crm.leads.read` or `crm.organisations.read` | Lead sources with stable `code` (D4). |
| GET | `/territories` | `crm.leads.read` or `crm.organisations.read` | Territory tree (flat list with `parent_id`). |
| POST | `/territories` | `crm.territories.manage` (company-wide) | Requires `Idempotency-Key`. |
| GET | `/lead-assignees` | `crm.leads.assign` | Active employees who may own leads (hold `crm.leads.manage`). |
| GET | `/organisations/{id}/360` | `crm.organisations.read` | Customer 360: account, contacts, addresses, leads, activities and a `not_yet_available` list naming the later-phase sections. |
| GET | `/organisations/{id}/addresses` | `crm.organisations.read` | |
| POST | `/organisations/{id}/addresses` | `crm.organisations.manage` | One default address per type. |
| PATCH | `/contacts/{id}` | `crm.organisations.manage` | `If-Match`. Set primary (unsets the previous one) or deactivate. |
| POST | `/leads/{id}/duplicate-matches/{match_id}/resolve` | `crm.duplicates.review` | Body `decision` (`confirmed`/`dismissed`), optional `note`. See ADR 0005. |
| POST | `/leads/{id}/duplicate-check` | `crm.leads.manage` | Re-runs matching after details change. |

### Differences from the spec, for GBO to accept or change

- **Null fields are omitted.** The spec's schemas don't declare fields as nullable, so CRM responses leave out fields that have no value instead of sending `null`.
- **`version` is added** to `Organisation`, `Contact` and `Lead`. It is the value the `ETag` carries, so clients can send `If-Match` without a separate GET.
- **Added lead fields:** `contact_name` is exposed as `name`. Also added are `organisation_name`, `organisation_type`, `gstin`, `campaign`, `crop_interest`, `priority`, `next_follow_up_at`, `notes`, `lost_reason`, `duplicate_check`, `matched_organisation_id` and `owner` (id plus name). Lead status gains `assigned`.
- **`PATCH /leads/{id}` also corrects contact details** (`name`, `phone`, `email`, `organisation_name`, `organisation_type`, `gstin`, `source_detail`, `campaign`, `crop_interest`) until the lead is converted. A phone or email must remain. Changing phone, email, GSTIN or business name re-runs duplicate matching on an open lead: pending matches that no longer apply are dismissed with a note, and new ones are recorded for review.
- **Lead list filters** go beyond the spec: `status` can repeat, plus `owner_id`, `unassigned`, `source`, `territory_id`, `due_before` (follow-up queue, ordered by due time) and `duplicate_check`.
- **`duplicate_check` is never `matched_existing`.** Matches are only flagged (`possible_duplicate`) and reviewed by a person; nothing is merged automatically (ADR 0005).
- **`POST /organisations?acknowledge_duplicates=true`.** Without it, a possible duplicate returns 409 `POSSIBLE_DUPLICATE` with `details.possible_matches`. With it, the account is created and the override is audited.
- **Conversion** returns 409 `LEAD_NOT_QUALIFIED`, `DUPLICATE_REVIEW_PENDING`, `LEAD_ALREADY_CONVERTED`, `ORGANISATION_BLOCKED` or `POSSIBLE_DUPLICATE`. In the last case, the new matches are saved on the lead for review. `LeadConvertResult` adds `contact_id`.
- **`Idempotency-Key`** is required on `POST /leads`, `/organisations`, `/territories` and `/leads/{id}/convert`, and optional on child records (`POST` contacts, addresses, activities). When sent, a retry replays the first response.
- **Organisation types** are the union of the SQL and API lists (D3). Contacts gain `preferred_language` (`en`, `hi`, `gu`).
- **`product_interest`** on leads is not stored yet. It needs the product catalogue from phase 3.

## Phase 3: products and sales

All sales rules that depend on open GBO decisions D1, D6 and D7 are provisional defaults. See `docs/decisions/0006-sales-provisional-rules.md`.

### Implemented from the spec

`GET/POST /products`, `GET/PATCH /products/{id}`, `GET/POST /quotations`, `GET/PATCH /quotations/{id}`, `POST /quotations/{id}/submit`, `POST /quotations/{id}/convert-to-order`, `GET/POST /sales-orders` and `GET/PATCH /sales-orders/{id}`. `test_contract.py` checks that responses validate against the spec's `Product`, `ProductPage`, `Quotation`, `QuotationPage`, `SalesOrder` and `SalesOrderPage` schemas.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/product-categories` | `products.read` | |
| POST | `/product-categories` | `products.manage` | Optional `Idempotency-Key`. |
| POST | `/products/{id}/variants` | `products.manage` | Optional `Idempotency-Key`. 409 `DUPLICATE_SKU` across products and variants. |
| PATCH | `/product-variants/{id}` | `products.manage` | `If-Match`. |
| GET | `/price-lists` | `products.read` | |
| POST | `/price-lists` | `products.pricing.manage` | Optional `Idempotency-Key`. Optional `customer_type` limits the list to one organisation type. |
| GET | `/price-lists/{id}` | `products.read` | With its prices. |
| PATCH | `/price-lists/{id}` | `products.pricing.manage` | `If-Match`. Name, dates, active. |
| PUT | `/price-lists/{id}/items/{variant_id}` | `products.pricing.manage` | Body `{unit_price}`. Sets or replaces a list price. |
| DELETE | `/price-lists/{id}/items/{variant_id}` | `products.pricing.manage` | |
| GET | `/sellable-variants` | `sales.quotations.manage` or `sales.orders.manage` | Query `organisation_id`, `currency`, `q`. Active variants with the customer's list price and the product's GST rate, for the line editor. |
| POST | `/quotations/{id}/send` | `sales.quotations.manage` | Body `{note?}`. Records that it was sent; nothing is sent to the customer. |
| POST | `/quotations/{id}/accept` | `sales.quotations.manage` | Body `{customer_reference?, note?}`. |
| POST | `/quotations/{id}/reject` | `sales.quotations.manage` | Body `{reason}`. The customer declined. |
| POST | `/quotations/{id}/revise` | `sales.quotations.manage` | Body `{reason}`. Freezes the current revision and returns to draft. |
| GET | `/quotations/{id}/revisions` | `sales.quotations.read` | Frozen earlier revisions. |
| POST | `/sales-orders/{id}/confirm` | `sales.orders.manage` | Goes to `pending_approval` if a line needs approval, otherwise `confirmed`. |
| POST | `/sales-orders/{id}/hold`, `/cancel` | `sales.orders.manage` | Body `{reason}`. |
| POST | `/sales-orders/{id}/release` | `sales.orders.manage` | |
| POST | `/sales-orders/{id}/amend` | `sales.orders.amend` | Body `{reason}`. Confirmed or on-hold order returns to draft. |
| GET | `/sales-orders/{id}/status-history` | `sales.orders.read` | |
| GET | `/approval-requests` | `sales.approvals.decide` | Query `status` (repeatable), `document_type`. |
| GET | `/approval-requests/{id}` | `sales.approvals.decide` | |
| POST | `/approval-requests/{id}/decide` | `sales.approvals.decide` | Body `{decision, note}` with `decision` = `approve` or `reject`; a note is required to reject. 403 `SELF_APPROVAL`. |
| GET | `/approval-policy` | any sales read or approval permission | |
| PATCH | `/approval-policy` | `sales.approval_policy.manage` | `If-Match`. `discount_free_limit_percent`, `require_approval_without_list_price`. |

Action endpoints accept an optional `If-Match` and return 412 on a stale version. `POST /quotations`, `POST /sales-orders` and `POST /quotations/{id}/convert-to-order` require `Idempotency-Key`.

### Differences from the spec, for GBO to accept or change

- **Lines take `variant_id`, not `product_id`** (D1: sell at variant level). Responses carry both.
- **Product type.** The API's `product_type` is the commercial class (fertilizer, biostimulant, …). The SQL column of that name holds the stock nature and is exposed as `stock_type`.
- **Statuses.** The SQL status lists are used. A quotation's `submitted` is `pending_approval`; quotation expiry is an `expired` flag, not a stored status (ADR 0006).
- **`discount_percent`** is a JSON number in responses, as in the spec; it is accepted as a number or decimal string.
- **Money** is a decimal string inside `Money{amount, currency}`, and quantities are `Quantity{value, unit}`.
- **Tax.** `tax_code` is not supported. Each line copies the product's GST rate (D7). Lines with no rate add no tax and are counted in `lines_without_tax_rate`; the Tally invoice remains the tax document.
- **Added fields:** `version`, `revision`, `expired`, `needs_approval`, `approval_reasons`, `approval` (summary), line `list_price`, `tax_amount` and `approval_reasons`, quotation `customer_reference`, `sent_at`, `decided_at`, order `customer_po_number`, `internal_notes`, `quotation_number`.
- **After confirmation** an order accepts only `requested_delivery_date`, `delivery_address_id` and `internal_notes` in `PATCH`; anything else returns 409 `AMENDMENT_REQUIRED`.

## Phase 4a: inventory and dispatch

Rules that depend on open GBO decisions D8 and D9 are provisional defaults. See `docs/decisions/0007-inventory-dispatch-provisional-rules.md`.

### Implemented from the spec

`GET /facilities`, `GET /inventory/availability`, `GET /batches`, `GET/POST /dispatches` and `GET /dispatches/{id}`. `test_inventory.py` checks that responses validate against the spec's `FacilityList`, `BatchPage`, `StockAvailability` and `DispatchPage` schemas.

Not implemented, on purpose:

- `POST /inventory/movements`. A free-form movement endpoint would let anyone with access post any quantity. Stock changes only through receipts, transfers, approved adjustments and dispatches (proposed below), each with its own permission and checks.
- `POST /inventory/reservations`. Stock is reserved when a dispatch is created and released when it is cancelled (D8 default), so a separate reservation call is not needed yet.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/facilities` | `inventory.facilities.manage` (company-wide) | Code is stored upper-case. 409 `DUPLICATE_FACILITY`. |
| PATCH | `/facilities/{id}` | `inventory.facilities.manage` (company-wide) | `If-Match`. Name, type, active. |
| POST | `/batches` | `inventory.batches.manage` | Batch-tracked products only. Starts `pending`. 409 `DUPLICATE_BATCH` per product. |
| GET | `/batches/{id}` | `inventory.read` | |
| POST | `/batches/{id}/quality` | `inventory.batches.quality` | `If-Match`. Body `{status, note}` with `status` = `released`, `quarantined` or `rejected`; a note is required unless releasing. |
| GET | `/inventory/stock` | `inventory.read` | Query `facility_id`, `product_id`, `variant_id`, `q`. On hand, reserved and available per facility and variant, with batches. |
| GET | `/inventory/movements` | `inventory.read` | The ledger. Query `facility_id`, `variant_id`, `batch_id`, `movement_type`, `from_date`, `to_date`. |
| POST | `/inventory/receipts` | `inventory.stock.receive` | Requires `Idempotency-Key`. Body `{facility_id, variant_id, batch_id?, quantity, reference, notes?}`; `reference` (GRN, supplier invoice, "Opening stock") is required. |
| POST | `/inventory/transfers` | `inventory.stock.transfer` | Requires `Idempotency-Key`. Posts a `transfer_out` and a `transfer_in` together. Only free (unreserved) stock moves. |
| GET | `/inventory/adjustments` | `inventory.read` | Query `status` (repeatable), `facility_id`. |
| POST | `/inventory/adjustments` | `inventory.adjustments.request` | Optional `Idempotency-Key`. Body `{facility_id, variant_id, batch_id?, direction, quantity, reason}`. Nothing moves until approved. |
| GET | `/inventory/adjustments/{id}` | `inventory.read` | |
| POST | `/inventory/adjustments/{id}/decide` | `inventory.adjustments.approve` | `If-Match`. Body `{decision, note}`; a note is required to reject. Approval posts the movement. 403 `SELF_APPROVAL`. |
| POST | `/inventory/adjustments/{id}/cancel` | `inventory.adjustments.request` | `If-Match`. The requester withdraws a pending request. |
| PATCH | `/dispatches/{id}` | `logistics.dispatches.manage` | `If-Match`. Date, invoice reference, e-way bill, notes. After dispatch only the references and notes change. |
| POST | `/dispatches/{id}/status` | `logistics.dispatches.manage` | `If-Match`. Body `{status}`: `picking`, `packed`, `ready` or `dispatched`; forward only, steps may be skipped. `dispatched` issues the stock and moves the order to `partially_fulfilled` or `fulfilled`. |
| POST | `/dispatches/{id}/cancel` | `logistics.dispatches.manage` | `If-Match`. Body `{reason}`. Before dispatch only; releases the reservations. |
| GET | `/dispatches/{id}/status-history` | `logistics.dispatches.read` | |
| GET | `/sales-orders/{id}/fulfilment` | `sales.orders.read` | Per line: ordered, in open dispatches, dispatched, remaining. |
| GET | `/dispatch-queue` | `logistics.dispatches.manage` | Confirmed, part-fulfilled and on-hold orders with what is left to dispatch, soonest requested delivery first. |

Error codes: 409 `INSUFFICIENT_STOCK`, `EXCEEDS_ORDER_QUANTITY`, `ORDER_NOT_DISPATCHABLE`, `BATCH_NOT_USABLE`, `ORDER_HAS_DISPATCHES` (cancel or amend an order that has a dispatch that is not cancelled), `FACILITY_INACTIVE`, `INVALID_STATUS`.

### Differences from the spec, for GBO to accept or change

- **Quantities are per variant**, in the variant's sales unit (`Quantity{value, unit}`). Availability takes `variant_id` (or a `product_id` with a single variant).
- **Movement types.** The spec's `dispatch`, `adjustment_in`, `production_output` and so on are returned; the database stores a type plus a direction (ADR 0007).
- **DispatchCreate** takes `order_id`, `facility_id` and lines of `{order_item_id, batch_id, quantity}`. Transporter, vehicle, LR number and freight belong to the shipment and arrive in phase 4b.
- **Dispatch statuses** are `planned`, `picking`, `packed`, `ready`, `dispatched` and `cancelled`.
- **Added fields:** `version`, dispatch `order_number`, `organisation_name`, `facility_name`, `dispatched_at/by`, `cancel_reason`, line `reservation_status`; batch `expired` and quality decision fields; stock `reserved` and per-batch breakdown.
- **Order holds.** A part-fulfilled order can be put on hold; releasing it returns it to the status it had before.

## Phase 4b: shipments, delivery confirmation, POD and claims

Rules that depend on open GBO decisions D9 to D12 are provisional defaults. See `docs/decisions/0008-delivery-provisional-rules.md`.

### Implemented from the spec

`POST /dispatches/{id}/shipments`, `GET /shipments/{id}`, `POST /shipments/{id}/tracking-events`, `POST /shipments/{id}/issues`, `POST /shipments/{id}/notify-customer`, `POST /shipments/{id}/delivery-confirmation`, `GET /public/delivery-confirmations/{token}`, `POST /public/delivery-confirmations/{token}/submit`, `POST /shipments/{id}/pod`, `POST /shipments/{id}/claims` and `POST /files/upload-intents`.

- `POST /dispatches/{id}/shipments`, `notify-customer`, `delivery-confirmation` and `claims` require `Idempotency-Key`; tracking events, issues and POD registration accept one.
- The two public endpoints need no sign-in. They are rate-limited per client (429 `RATE_LIMITED`), send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`, and return the same 404 for every unusable link.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/shipments` | `logistics.shipments.read` | The board. Query `state` (`open`, default; `closed`; `all`), `status` and `attention` (repeatable), `order_id`, `dispatch_id`, `q`. |
| PATCH | `/shipments/{id}` | `logistics.shipments.manage` | `If-Match`. Transporter, vehicle, driver phone, LR, tracking reference, expected delivery, notes. |
| POST | `/shipments/{id}/cancel` | `logistics.shipments.manage` | `If-Match`. Body `{reason}`. Only a shipment with no tracking, confirmation, POD or claim (409 `SHIPMENT_IN_USE`). |
| POST | `/shipments/{id}/close` | `logistics.shipments.manage` | `If-Match`. Body `{note?}`. Delivered or returned, POD verified, every claim closed (409 `SHIPMENT_NOT_CLOSABLE` lists what is missing). A note is required unless the customer confirmed a complete delivery. |
| GET | `/shipments/{id}/issues` | `logistics.shipments.read` | |
| PATCH | `/logistics-issues/{id}` | `logistics.shipments.manage` | `If-Match`. Status, severity, resolution notes. |
| POST | `/shipments/{id}/delivery-confirmation/revoke` | `logistics.customer.notify` | `If-Match`. Body `{reason}`. 409 `NO_LIVE_LINK`. |
| POST | `/shipments/{id}/delivery-confirmations` | `logistics.shipments.manage` | Requires `Idempotency-Key`. Records an answer the customer gave by phone or in person (`staff_recorded`). |
| GET | `/shipments/{id}/delivery-confirmations` | `logistics.shipments.read` | |
| GET | `/shipments/{id}/notifications` | `logistics.shipments.read` | Messages queued and sent, with masked recipient. |
| GET | `/shipments/{id}/pod` | `logistics.shipments.read` | |
| POST | `/pod/{id}/verify` | `logistics.pod.verify` | `If-Match`. Not by the uploader (403 `SELF_VERIFICATION`). |
| POST | `/pod/{id}/reject` | `logistics.pod.verify` | `If-Match`. Body `{reason}`. Not by the uploader. |
| GET | `/claims` | `logistics.shipments.read` | Query `status` (repeatable), `shipment_id`, `q`. |
| GET | `/claims/{id}` | `logistics.shipments.read` | |
| GET | `/claims/{id}/status-history` | `logistics.shipments.read` | |
| POST | `/claims/{id}/evidence` | `logistics.claims.raise` | Body `{file_ids}`: uploaded `claim_evidence` files. |
| POST | `/claims/{id}/review` | `logistics.claims.decide` | `If-Match`. `open` → `under_review`. |
| POST | `/claims/{id}/decide` | `logistics.claims.decide` | `If-Match`. Body `{decision, resolution_type?, approved_amount?, note}`. Not by the raiser (403 `SELF_APPROVAL`). |
| POST | `/claims/{id}/settle` | `logistics.claims.decide` | `If-Match`. Body `{settlement_reference, note?}`: the Tally credit note, refund or replacement reference. |
| POST | `/claims/{id}/close` | `logistics.claims.decide` | `If-Match`. Body `{reason}`. From open, under review, rejected or settled. |
| PUT | `/files/{id}/content?expires&signature` | signed URL | The upload itself. Checks size (10 MB), type by content (PDF, JPEG, PNG, WebP) and records a SHA-256 checksum. 204. |
| GET | `/files/{id}/content` | read access to the shipment or claim | Download with `nosniff` and a sandbox CSP. |

`DispatchOut` also gains `shipment_id`, `shipment_number` and `shipment_status`. Contacts gain `whatsapp_opt_in`, `whatsapp_opt_in_source` (create and patch) and `whatsapp_opt_in_at` (read).

Error codes: 409 `SHIPMENT_EXISTS`, `DISPATCH_NOT_DISPATCHED`, `SHIPMENT_IN_USE`, `SHIPMENT_NOT_CLOSABLE`, `SHIPMENT_CLOSED`, `ALREADY_CONFIRMED`, `NO_LIVE_LINK`, `NO_WHATSAPP_CONTACT`, `WHATSAPP_NOT_OPTED_IN`; 422 `OTP_NOT_AVAILABLE`, `TEMPLATE_LANGUAGE_UNAVAILABLE`; 403 `SELF_VERIFICATION`, `SELF_APPROVAL`; 503 `WHATSAPP_NOT_CONFIGURED`, `FILE_STORAGE_NOT_CONFIGURED`; 429 `RATE_LIMITED`.

### Differences from the spec, for GBO to accept or change

- **Public lines use `line_ref`** (the shipment line number) instead of `dispatch_item_id`, so internal ids never reach the customer. `PublicConfirmationView` items carry `line_ref`; the view also shows `lr_number`.
- **Submit lines** are needed only for "received with a difference" and may include `damaged_quantity`. Quantities are `{value, unit?}`; the unit is optional and, if sent, must match the line's unit.
- **Channels.** The confirmation link goes by `whatsapp` only (D10). `secure_link` on `notify-customer` is refused; there is no OTP yet.
- **Languages.** Only English templates exist; `hi` and `gu` return 422 until GBO supplies approved wording.
- **Shipment statuses** are defined (transport, confirmation and POD are separate fields; see ADR 0008), with `open_claims`, `attention` flags, the confirmation link's state, line quantities received, damaged and short, and close and cancel fields.
- **Tracking** is manual only: `tracking_mode: carrier_api` and event `attachment_id` are refused (attach photos as POD instead). Issue `attachment_ids` must be empty for now.
- **Issue statuses** add `waiting_external` (waiting for the transporter).
- **Claim types** add `rejection` (goods refused by the customer). Claims are INR only and carry decision and settlement fields.
- **Upload purposes** `pod` and `claim_evidence` only; the others arrive with their modules.
- `ConfirmationRequestResult` adds `notification_id`, and in development and test only `preview_url`.

## Phase 5: TallyPrime integration core

The safe core only. Parsing, snapshots and reconciliation are provisional until GBO's TallyPrime is inspected (D13). See `docs/decisions/0009-tally-integration-core.md`.

### Implemented from the spec

`GET /tally/sync-runs`, `POST /tally/sync-runs`, `POST /tally/connector/heartbeat`, `GET /tally/connector/jobs/next` and `POST /tally/connector/jobs/{jobId}/result`.

- Connector endpoints take the connector's bearer credential (`connectorAuth`), never an employee session. A missing, rotated-out or revoked credential is 401 and is audited.
- `POST /tally/sync-runs` returns 202 with the run and accepts an optional `Idempotency-Key`. A second sync for a company that already has one queued or running is 409 `SYNC_IN_PROGRESS`.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| POST | `/tally/connector/jobs/{id}/batches` | connector credential | Body `{batch_no, schema_version: "gbo.tally.v1", record_type, records[]}`, up to 2,000 records. 201, or 200 with `duplicate: true` for the same batch again; 409 `BATCH_CONFLICT` for a different batch with the same number; 409 `JOB_NOT_LEASED`, `JOB_TAKES_NO_DATA`; 422 `SCOPE_NOT_REQUESTED`. |
| GET | `/tally/connectors` | `tally.read` | Health (`online`, `degraded`, `stale`, `never_seen`, `revoked`), last heartbeat, version, companies seen. Never the credential or its hash. |
| POST | `/tally/connectors` | `tally.connectors.manage` | Body `{connector_name}`. 201 with the credential, shown once (`Cache-Control: no-store`). Not replayable by idempotency key, so the credential is never stored. |
| POST | `/tally/connectors/{id}/rotate-credential` | `tally.connectors.manage` | `If-Match`. A new credential, shown once; the old one works for 24 hours. |
| POST | `/tally/connectors/{id}/revoke` | `tally.connectors.manage` | `If-Match`. Body `{reason}`. Stops both credentials and cancels queued work. |
| GET | `/tally/companies` | `tally.read` | With the connector, approved data types and the last successful sync. |
| POST | `/tally/companies` | `tally.connectors.manage` | Body `{connector_id, tally_company_name, tally_company_guid?, financial_year_start?, financial_year_end?, is_primary?, allowed_scopes?}`. 409 `PRIMARY_EXISTS`, `DUPLICATE_COMPANY`, `CONNECTOR_REVOKED`. |
| PATCH | `/tally/companies/{id}` | `tally.connectors.manage` | `If-Match`. Connector, GUID, financial year, primary, active, approved data types. |
| GET | `/tally/sync-runs/{id}` | `tally.read` | With `reconciliation` and `batches`. |
| POST | `/tally/sync-runs/{id}/cancel` | `tally.sync.request` | Body `{reason}`. Queued or running, before the connector reports back (409 `IMPORT_IN_PROGRESS` after). |
| GET | `/tally/sync-errors` | `tally.read` | Query `sync_run_id`, `open_only`. |
| POST | `/tally/sync-errors/{id}/resolve` | `tally.mapping.manage` | Body `{note}`. 409 `ALREADY_RESOLVED`. |
| GET | `/tally/ledger-maps` | `tally.read` | Query `tally_company_id`, `status` (repeatable), `parent_group`, `q`. |
| POST | `/tally/ledger-maps/{id}/confirm` | `tally.mapping.manage` | `If-Match`. Body `{organisation_id}`. Re-links the ledger's current snapshots. |
| POST | `/tally/ledger-maps/{id}/unmap` | `tally.mapping.manage` | `If-Match`. Body `{reason, ignore?}`; `ignore: true` marks it "not a customer". |
| GET | `/tally/invoices` | `tally.read` | Current versions. Query `tally_company_id`, `organisation_id`, `q`, `include_cancelled`. |
| GET | `/tally/receipts` | `tally.read` | As above, with bill allocations. |
| GET | `/tally/credit-notes` | `tally.read` | As above. |
| GET | `/tally/outstanding` | `tally.read` | Latest finished sync with outstanding bills. Query `tally_company_id`, `organisation_id`, `overdue_only`. Returns `as_of_date`, `total_pending`, `provisional: true`. |
| GET | `/tally/reconciliation/dispatch-invoices` | `tally.read` | Each dispatched consignment's `invoice_reference` against Tally invoices. Query `match`, `from_date`, `to_date`. Returns `counts` per result and `provisional: true`. |

### Differences from the spec, for GBO to accept or change

- **Sync run statuses** add `cancelled`. `SyncRun` also carries the company, scope, mode, dates, who asked, timings, counts and the job's status.
- **`TallySyncRequest`** adds `sync_type` (`export_tally_data`, default, or `test_connection`). An empty `data_scope` means everything the company is approved for. The broad `vouchers` scope is refused (422): ask for `sales_invoices`, `receipts` or `credit_notes` by name. A scope the company is not approved for is 403 `SCOPE_NOT_ALLOWED`.
- **`ConnectorJob.job_type`** is `export_tally_data` or `test_connection`; `reconcile` is not offered. The payload has a fixed shape: `{schema_version, tally_company_name, tally_company_guid, data_scope, from_date, to_date, mode, max_batch_records}`.
- **`ConnectorJobResult.errors`** items are `{record_type?, external_record_key?, error_code, message}`. The result adds `control_totals: [{record_type, count, amount?}]`.
- **`ConnectorHeartbeat.connector_id`** must be the credential's own connector (403 `CONNECTOR_MISMATCH`); diagnostics over 8 KB are replaced with `{truncated: true}`.

## Phase 6a: manufacturing and quality control

BOMs, production orders and QC tests. Agronomy follows in phase 6b below. See `docs/decisions/0010-manufacturing-qc-provisional-rules.md`.

### Implemented from the spec

`GET /manufacturing/production-orders`, `POST /manufacturing/production-orders` and `POST /manufacturing/production-orders/{productionOrderId}/complete`.

- `ProductionOrderCreate` takes `bom_id` (required, an approved BOM) instead of `product_id`: the BOM fixes the output variant. `planned_quantity` is in the variant's sales unit. The response adds `status`, `materials` (required and issued per BOM line), `issues`, `output_batch_id`/`output_batch_number`, `bom_version`, `facility_name` and `version`.
- `ProductionCompletion` is `actual_output`, `batch_number`, `manufacture_date`, plus optional `expiry_date` and `notes`. It needs an `Idempotency-Key`, requires every BOM line to have material issued (409 `MATERIALS_NOT_ISSUED`) and returns the order (200). The output batch starts `pending`.
- The order number is `PR/2026-27/000001`.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/manufacturing/boms` | `manufacturing.read` | Query `variant_id`, `status` (repeatable). |
| POST | `/manufacturing/boms` | `manufacturing.boms.manage` | Body `{output_variant_id, output_quantity, items[{input_variant_id, quantity}], notes?}`. Creates a draft; versions are `v1`, `v2`… per output variant. |
| GET | `/manufacturing/boms/{id}` | `manufacturing.read` | |
| PATCH | `/manufacturing/boms/{id}` | `manufacturing.boms.manage` | `If-Match`. Draft only (409 `INVALID_STATUS`); `items` replaces all lines. |
| POST | `/manufacturing/boms/{id}/approve` | `manufacturing.boms.approve` | `If-Match`. 409 `SELF_APPROVAL` for the author. |
| POST | `/manufacturing/boms/{id}/retire` | `manufacturing.boms.manage` | `If-Match`. Body `{reason}`. Approved BOMs only. |
| GET | `/manufacturing/production-orders/{id}` | `manufacturing.read` | With materials and issues; `ETag`. |
| POST | `/manufacturing/production-orders/{id}/release` | `manufacturing.production.manage` | `If-Match`. 409 `BOM_NOT_APPROVED` if the BOM was retired. |
| POST | `/manufacturing/production-orders/{id}/cancel` | `manufacturing.production.manage` | `If-Match`. Body `{reason}`. Planned or released only. |
| POST | `/manufacturing/production-orders/{id}/issue-materials` | `manufacturing.production.manage` | `Idempotency-Key` required. Body `{lines[{bom_item_id, batch_id?, quantity, notes?}]}`. Posts `production_consumption` movements. 409 `INSUFFICIENT_STOCK`, `BATCH_NOT_USABLE`. |
| GET | `/batches/{id}/qc-tests` | `manufacturing.read` | Tests (latest per parameter marked), `ready_for_release`, `blockers`. |
| POST | `/batches/{id}/qc-tests` | `manufacturing.qc.record` | Body `{parameter, unit?, spec_min?, spec_max?, result_value?, result_text?, outcome, note?}`. 422 if the outcome contradicts a numeric result and its limits. Append-only. |
| GET | `/batches/{id}/genealogy` | `manufacturing.read` | The order that made the batch, its input batches, and orders that used it as an input. |

### Differences from the spec, for GBO to accept or change

- **`POST /batches/{id}/quality`** (phase 4a) now returns 409 `QC_REQUIRED`, `QC_FAILED` or `SELF_RELEASE` when releasing a batch that came from a production order.
- **Quantities** are per variant in the sales unit, so `ProductionOrder` carries `variant_id`/`sku` where the spec has `product_id`.
- **Not built:** BOM-level QC specifications (limits are entered per test), by-products and scrap, partial completion.

## Phase 6b: agronomy farms, cases and reviewed recommendations

Farms, cases and recommendations with a review gate (spec-review 4.9, S4, D14 default). See `docs/decisions/0011-agronomy-review-provisional-rules.md`.

### Implemented from the spec

`GET`/`POST /agronomy/farms`, `GET`/`POST /agronomy/cases` and `POST /agronomy/cases/{caseId}/recommendations`.

- **`Farm`** adds `primary_crop`, `variety`, `irrigation_source`, `location_text`, `area`/`area_uom`, `attributes`, `organisation_name`, `version`. `GET /agronomy/farms` takes `q`, `crop`, `organisation_id`.
- **`AgronomyCaseCreate`** keeps `crop`, `variety`, `plant_age_years`, `growth_stage`, `problem_summary`, `symptoms`, `assigned_to`, and adds `severity`. **`paclobutrazol_history` and `pump_capacity_litres` are not fields**: crop-specific facts go in `attributes` (flat object, `snake_case` names, text/number/boolean/text-list values, at most 30). `photo_file_ids` is not built. Case `status` follows the database: `open`, `assigned`, `investigating`, `recommendation_given`, `follow_up`, `resolved`, `closed` (the spec's `assessing` and `recommendation_pending` are replaced). The response adds `case_number` (`AG/2026-27/000001`), `recommendation_count`, `pending_review_count`, `version`.
- **`RecommendationCreate`** has no `author_id` and no `review_status`: sending either is 422, and the server sets the author from the signed-in person and `review_status` to `pending_review`. `products[]` becomes `items[{product_id?, product_name?, dose?, application_method?, timing?}]` where `dose` is free text, not a `Quantity`, because GBO has not defined agronomy units. `ai_generated`, `safety_notes`, `source_references` and `follow_up_date` are kept. `review_status` values are `pending_review`, `approved`, `rejected` (`not_required` is not offered).
- `POST` calls accept an optional `Idempotency-Key`. Writes need company-wide grants.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/agronomy/farms/{id}` | `agronomy.read` | `ETag`. |
| PATCH | `/agronomy/farms/{id}` | `agronomy.farms.manage` | `If-Match`. |
| GET | `/agronomy/cases/{id}` | `agronomy.read` | With recommendations; `ETag`. |
| PATCH | `/agronomy/cases/{id}` | `agronomy.cases.manage` | `If-Match`. Edit, assign (`assigned_to`) or move `status` to `investigating`, `follow_up`, `resolved`, `closed`. 409 `INVALID_TRANSITION`, `CASE_CLOSED`. |
| GET | `/agronomy/recommendations` | `agronomy.read` | Query `review_status` (repeatable), `case_id`, `follow_up_by` (approved, no outcome yet, due by that date). |
| GET | `/agronomy/recommendations/{id}` | `agronomy.read` | `ETag`. |
| PATCH | `/agronomy/recommendations/{id}` | `agronomy.recommendations.write` | `If-Match`. Author only, while pending (409 `NOT_AUTHOR`, `INVALID_STATUS`). |
| POST | `/agronomy/recommendations/{id}/approve` | `agronomy.recommendations.review` | `If-Match`. Body `{note?}`. 409 `SELF_REVIEW` for the author, `INVALID_STATUS` if already decided. |
| POST | `/agronomy/recommendations/{id}/reject` | `agronomy.recommendations.review` | `If-Match`. Body `{reason}`. Same conflicts. |
| POST | `/agronomy/recommendations/{id}/outcome` | `agronomy.cases.manage` | `If-Match`. Body `{outcome, notes?, follow_up_date?}`. Approved only (409 `NOT_APPROVED`). |

### Differences from the spec, for GBO to accept or change

- Adding a recommendation on a resolved or closed case is 409 `CASE_CLOSED`.
- **Not built:** photo and test-file links, retention and consent fields for farmer data (S10), configured per-crop field sets, customer messaging, AI generation.

## Phase 7: command centre (ADR 0012)

`GET /intelligence/dashboard` is implemented with a **different response shape**, and the spec's `Dashboard` schema is not used:

- The response is `{from_date, to_date, facility_id?, generated_at, sections[], omitted_sections[], not_included[], status_note}`. Each section carries `source`, `scope`, `as_of`, `kpis[{key, label, value, definition}]` and `breakdowns[]`, so the KPI definition, data source, freshness and scope are always shown (build prompt K). Values are strings so amounts never lose precision.
- The spec's `sales.receivables` and the `crm` block are not provided: receivables come from Tally snapshots (D13, provisional) and are not mixed into operational figures; a CRM section is not part of this slice.
- Needs `command_centre.view`; each section also needs that module's `*.view` permission company-wide, otherwise it is listed in `omitted_sections`. `from_date`, `to_date` (default: last 30 days) and `facility_id` are as in the spec.

### Proposed additions

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/reports` | `reports.view` | Reports the person may export. |
| GET | `/reports/{report}/export.csv` | `reports.view` and the section's module view permission, company-wide | CSV (UTF-8 with BOM), at most 5,000 rows (`X-Export-Truncated`), formula-safe cells, one audit entry per export. Reports: `sales-orders`, `stock`, `expiring-batches`, `claims`, `logistics-issues`, `production`, `qc-tests`, `agronomy-review`. |

## Not included yet

- Browser OIDC sign-in (authorisation-code + PKCE). The API already validates OIDC bearer tokens; the browser flow waits on GBO choosing an identity provider.
- A typed client package generated from this schema. The web app uses a small hand-written client for now.
