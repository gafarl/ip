# Changelog

## Unreleased: phase 7, second slice (more exports and drill-down)

Read-only, no migration, no new permissions; still on draft definitions (ADR 0012, "Second slice").

### Added
- API: reports `expiring-batches`, `logistics-issues` and `qc-tests`, each backing a dashboard figure, with the same access rule, row cap, formula-safe cells and audit entry as the first five. `GET /reports` lists them by access.
- Web: per-section "Open <module>" links and "Download CSV" on the Command Centre, a facility filter and 7/30/90-day presets, and a link from Reports to the audit log for people who may read it.

### Not yet
- Everything listed under the first slice's "Not yet", plus fiscal-year presets and facility-scoped manager views (waiting on GBO).

## Unreleased: phase 7, command centre, reports and CSV export

Read-only dashboards and CSV reports over existing data, on draft KPI definitions that management has not signed off (ADR 0012). No migration and no new permissions.

### Added
- API: `GET /intelligence/dashboard` with five sections (sales, stock, dispatch and claims, production and QC, agronomy review queue), each stating its KPI definitions, data source, scope and as-of time. Period (default last 30 days, Indian business day) and facility filters. A section appears only to someone holding that module's view permission company-wide, otherwise it is named as omitted.
- API: `GET /reports` and `GET /reports/{report}/export.csv` (`sales-orders`, `stock`, `claims`, `production`, `agronomy-review`). Formula-safe cells, a 5,000-row cap flagged by `X-Export-Truncated`, and one audit entry per export (the export fails if it cannot be saved).
- Web: Command Centre page with a date filter, and a Reports page with download buttons; both modules now open from the navigation.
- Docs: ADR 0012, role matrix row and question 14, OpenAPI changes (the dashboard response differs from the spec's `Dashboard`).

### Not yet
- Management sign-off of KPI definitions and reconciliation of totals; Tally-based figures (receivables), kept apart from operational data; marketing and digital intelligence; export-management (trade) workflows; scheduled reports; large extracts as background jobs; AI features.

## Unreleased: phase 6b, agronomy farms, cases and reviewed recommendations

Farms, farmer cases and recommendations that always need a second person's review, on provisional rules (ADR 0011, spec-review D14 default).

### Added
- Migration `0010`: crop context, `attributes` (jsonb), symptoms and author on farms and cases; recommendation items, safety notes, sources, `ai_generated`, review and outcome fields, with `row_version`, `updated_at` trigger and database checks (author cannot review, rejection needs a reason, outcome only after approval); five `agronomy.*` permissions with draft grants. No new tables.
- API: farms (register, edit); cases (open, edit, assign, status moves, numbered `AG/…`); recommendations (author server-derived, always `pending_review`, author edits while pending); approve and reject by a different reviewer with `If-Match`; follow-up queue and outcomes.
- Web: Agronomy Support module with Farmer cases, Review queue and Farms.
- Docs: ADR 0011, role matrix rows and question 13, OpenAPI changes.

### Not yet
- Customer messaging (none exists), photo and test-file links, retention and consent for farmer data, configured per-crop field sets, AI generation.

## Unreleased: phase 6a, manufacturing and quality control

BOMs, production orders, QC tests and batch genealogy, on provisional rules (ADR 0010). Agronomy farms, cases and reviewed recommendations (phase 6b) wait for D14.

### Added
- Migration `0009`: variant-level BOMs with author and approver, production orders with output batch and who/when, material issues linked to the stock ledger, append-only QC tests, and five `manufacturing.*` permissions with draft grants.
- API: BOM create, edit (draft), approve (never by the author) and retire; production orders plan, release, issue materials, complete (creates a `pending` output batch and posts `production_output`) and cancel; QC tests per batch; batch genealogy in both directions.
- Release gate: a batch made in production can be released only with passing QC (latest result per parameter) and not by the person who completed its order. Batches from receipts are unaffected.
- Web: Manufacturing module with Production orders, Bills of materials and Batch quality (tests, genealogy, release).
- Docs: ADR 0010, role matrix rows and question 12, OpenAPI changes.

### Not yet
- Agronomy (6b); QC specifications per product (GBO has not supplied limits); by-products, scrap and partial completion; outbox events for production.

## Unreleased: phase 5, TallyPrime integration core

The safe core only. Reading GBO's real TallyPrime is not built, and parsing, snapshots and reconciliation are provisional until the installation is inspected (D13). See `docs/decisions/0009-tally-integration-core.md`.

### Added
- Migration `0008`:
  - Tally connectors (hashed, rotatable credential and heartbeat state), connector jobs and uploaded payload batches (raw payload deleted after 30 days), and reconciliation results.
  - Snapshots keyed on Tally GUID and financial year, keeping history when a voucher changes: invoices, receipts with bill allocations, credit notes, and outstanding bills per sync.
  - Ledger maps that list unmapped ledgers, with suggestions; resolvable sync errors; sync runs with the API's statuses and the stored request.
  - Four company-wide Tally permissions with draft grants.
- Connector protocol: heartbeat, job lease (15 minutes, 3 tries), batch upload (idempotent by batch number and hash) and result with control totals. The connector has its own credential, shown once, rotatable with a 24-hour grace period, and revocable.
- Staff API: connectors, companies, sync requests and cancellation, run detail with reconciliation, sync errors, ledger mapping (confirm, change, remove, not a customer), current invoices, receipts and credit notes, outstanding bills, and the dispatch-to-invoice check.
- Worker: the `tally.import` outbox topic imports batches; `purge_payloads` deletes old raw uploads.
- `connectors/tally-windows`: the `gbo_tally_connector` package.
  - It only calls out, refuses a Tally address outside the PC or office network, and runs only `test_connection` and `export_tally_data`.
  - It reads from made-up fixture files. The TallyPrime reader only checks that Tally answers.
- Web: Finance & Tally module with Tally sync (connectors, companies, request form, runs), run detail, Ledger mapping, Invoices & receipts, Outstanding and Dispatch check. Pages showing imported data are marked provisional.
- Docs: ADR 0009, `docs/integrations/tallyprime.md`, `docs/runbooks/tally-connector.md`.

### Changed
- Voucher, invoice and receipt keys no longer rely on the voucher number alone, which restarts each financial year (spec review 4.8).

### Not yet
- Reading data from GBO's TallyPrime, incremental and full-reconciliation semantics, packaging the connector as a Windows service, and showing Tally data to sales roles or on the customer page.

### Verified
- Backend: 189 tests (including 14 for the connector package and an end-to-end run of the real connector against the API), ruff and mypy clean; migration upgrade, downgrade and upgrade on the development database.
- Web: lint, type check, 62 unit tests and production build pass.
- In the browser against the local stack, with fictional data:
  - register a connector (credential shown once) and a company, then request a sync;
  - run the connector once from the command line with the fixture files, then relay the worker;
  - the run page refreshed itself to "Succeeded" with every reconciliation line matching;
  - map a ledger to a dev customer, and see the invoices and outstanding bills follow it;
  - the dispatch check flags a dev dispatch whose invoice number is not in Tally;
  - the auditor sees everything read-only, and a sales manager gets no access;
  - the run page has no horizontal overflow at 375 px.

## Unreleased: phase 4b, shipments, delivery confirmation, POD and claims

Rules that depend on open GBO decisions D9 to D12 are provisional defaults. See `docs/decisions/0008-delivery-provisional-rules.md`.

### Added
- Migration `0007`:
  - Shipments (one per dispatch), shipment lines, tracking events, logistics issues, confirmation tokens (hash only), delivery confirmations, POD documents, claims with status history and evidence, and notification events.
  - Stored-file metadata (purpose, status, scan status, upload expiry) and WhatsApp opt-in fields on contacts.
  - Seven shipment, POD and claim permissions with draft grants, and `logistics.view` for `finance` (see `docs/role-permission-matrix.md`).
- Shipments registered from a dispatched dispatch, with manual tracking. Transport status, the customer's confirmation, POD and claims are tracked separately, and the board flags what each shipment still needs.
- The customer's delivery-confirmation link, sent by WhatsApp: one live link per shipment, 72 hours, works once, and only the hash of its token is stored. Customers answer on a public page (complete, with a difference per line, or not received). Staff can record an answer given by phone.
- A WhatsApp adapter with a log-only provider that sends nothing. Messages need a contact with a recorded opt-in; changing the number clears it. English draft templates only.
- File uploads through short-lived signed URLs, checked by size and content type, with a checksum. Local storage in development and test only.
- POD upload and verification by someone other than the uploader. Claims raised from a shipment, decided by someone other than the raiser, settled with a Tally reference and closed. GBO-IP records the decision only.
- Shipments close once delivered or returned, POD verified and every claim closed; without the customer's full confirmation a note is required.
- Worker: the outbox relay sends queued WhatsApp messages; `python -m gbo_worker` runs it once.
- Web: Shipments and Claims under Dispatch & Logistics; shipment detail (tracking, customer messages and link, confirmations, POD, claims, issues, close and cancel); claim detail (review, decide, settle, close, evidence); register-shipment on the dispatch page; shipment status on the order's dispatches; WhatsApp opt-in on customer contacts; and the public confirmation page at `/confirm/{token}`.
- Config: `GBO_SIGNING_KEY`, `GBO_PUBLIC_WEB_URL`, `GBO_WHATSAPP_PROVIDER`, `GBO_FILE_STORAGE_BACKEND`. Staging and production refuse the log provider, local storage, a missing or short signing key, and a non-https web address.

### Changed
- The Logistics menu opens the first page a person can use, so `finance` lands on Shipments.
- The customer page's "not yet available" list no longer lists phase 4 items.

### Not yet
- A real WhatsApp provider and approved templates (including Hindi and Gujarati), OTP, object storage with malware scanning, a shared rate limiter, a transporters master and carrier tracking, and shipments on the customer page.

### Verified
- Backend: 163 tests, ruff and mypy clean; migration upgrade/downgrade and contract tests pass. A test checks the raw link token appears in no table.
- Web: lint, type check, 56 unit tests and production build pass.
- In the browser against the local stack, with fictional data: register a shipment from a dispatch → request the link without a WhatsApp contact (refused) → add a contact with opt-in → mark delivered → request the link → worker "sends" it through the log provider → customer page at 375 px, answered "with a difference" (5 of 6 received, 1 damaged) → the same link then shows "cannot be used" → POD uploaded by dispatch and verified by a sales manager → claim raised by one manager, which they cannot decide, approved and settled by another, then closed → shipment closed with a note. File upload was exercised through the API, since the browser pane cannot pick local files.

## Unreleased: phase 4a, inventory and dispatch

Rules that depend on open GBO decisions D8 and D9 are provisional defaults. See `docs/decisions/0007-inventory-dispatch-provisional-rules.md`.

### Added
- Migration `0006`:
  - Stock movements carry the variant, a direction and a unit; batches carry quality decisions; dispatches carry dispatch and cancellation details; reservations link to dispatch lines.
  - `logistics.dispatch_status_history` and `inventory.stock_adjustments` (never decided by the requester).
  - Ten inventory and dispatch permissions with draft grants, and `inventory.view` for `finance` (see `docs/role-permission-matrix.md`).
- Facilities, and batches that start "awaiting quality release". Only released, unexpired batches can be reserved or dispatched.
- An append-only stock ledger. On hand, reserved and available are worked out from it per facility, variant and batch; concurrent requests for the same stock are serialised.
- Receipts (with a required reference), transfers between facilities, and adjustments that someone other than the requester must approve.
- Dispatches: planning one reserves the stock; picking, packed and ready are optional steps; marking it dispatched issues the stock and moves the order to part-fulfilled or fulfilled. A dispatch can be cancelled before it leaves, which releases its stock. An order with a live dispatch cannot be cancelled or amended. Held orders and quarantined or expired batches cannot be dispatched.
- Part-fulfilled orders can be put on hold; releasing returns them to their earlier status.
- Web: Stock, Batches, Stock ledger, Adjustments and Facilities under Inventory; Ready to dispatch, Dispatches, plan-a-dispatch and dispatch detail under Dispatch & Logistics; a Fulfilment section on the order page.
- Dev seed: `DEV-WAREHOUSE`, `DEV-DISPATCH` and `DEV-PRODMGR`, two fictional facilities, three fictional batches (one awaiting release) and opening stock.

### Not yet (phase 4b)
- Shipments, tracking, the customer delivery-confirmation link, proof of delivery, claims and the WhatsApp adapter.

### Verified
- Backend: 143 tests, ruff and mypy clean; migration upgrade/downgrade and contract tests pass. The dev seed was run twice on a fresh database without duplicating stock.
- Web: lint, type check, 47 unit tests and production build pass.
- In the browser against the local stack: stock view with batch breakdown; plan a dispatch from the queue (only the released batch offered) → reserved → packed → dispatched; order shows part-fulfilled with 4 left; ledger shows the issue against the dispatch number; an adjustment request shows no approve button to its requester; no horizontal overflow at 375 px.

## Unreleased: phase 3, products and sales

All sales rules that depend on open GBO decisions D1, D6 and D7 are provisional defaults. See `docs/decisions/0006-sales-provisional-rules.md`.

### Added
- Migration `0005`:
  - Product class, description and GST rate; variant sales unit; price-list customer type.
  - Quotation revisions, terms and customer-answer fields; line numbers, units, list price, discount and tax amount on quotation and order lines.
  - `sales.quotation_revisions`, `sales.approval_requests` (one pending request per document, never decided by its requester) and a one-row `sales.approval_policy`.
  - Ten product and sales permissions with draft grants (see `docs/role-permission-matrix.md`).
- Product catalogue: products, categories and pack variants, with SKUs unique across both. Changing a GST rate affects new lines only.
- Price lists per currency, optionally per customer type. The customer's type beats a general list; then the latest start date wins.
- Quotations: draft, submit, approval, record as sent, record the customer's acceptance or refusal, revise (earlier revisions frozen), and convert to a sales order. Expired quotations are flagged and blocked.
- Sales orders: from an accepted quotation or entered directly; confirm, hold, release, cancel and amend, with a full status history. After confirmation only the delivery date, delivery address and internal notes can change without an amendment.
- Approvals: a discount above the free limit (default 0%), a price below list, or a line with no list price sends the document to a manager. Nobody can approve their own request. Lines carried unchanged from an approved quotation are not re-approved on the order. The threshold is configurable.
- Money is decimal throughout; line totals round half-up to 2 places; GST is indicative and the Tally invoice stays the tax document.
- Web: Quotations, Orders and Approvals under Sales & Orders; Catalogue and Price lists under Products & Pricing; quotations and orders on the customer 360 page with "New quotation" and "New order" shortcuts; print styles.
- Dev seed: `DEV-SALESMGR2` (second approver) and a fictional catalogue and price list.

### Verified
- Backend: 140 tests, ruff and mypy clean; migration upgrade/downgrade and contract tests pass.
- Web: lint, type check, 39 unit tests and production build pass.
- In the browser against the local stack: quotation with a discount → blocked self-approval → approval by a second manager → sent → accepted → converted → confirmed → hold → release; price list editing; variant editing; customer 360 sections; no horizontal overflow at 375 px.

## Unreleased: pre-pilot fixes

### Added
- Lead contact details can be corrected after capture ("Correct details" on the lead page; `PATCH /leads/{id}` accepts name, phone, email, business name and type, GSTIN, campaign and crop interest). Changing a match key re-runs duplicate matching: stale pending matches are dismissed with a recorded reason and new matches go to review. Not allowed once converted.
- Scope picker on the employees screen. Grants can be company-wide, own records only, or limited to a territory (shown as a path, e.g. "State › District"), facility or department. Existing grants and the revoke dialog name their scope. New endpoint `GET /admin/scope-targets`.

### Verified
- Every CI step except the Docker image build and image scan was run locally: backend lint, format, type check, 126 tests and `pip-audit` (no known vulnerabilities); web clean `npm ci`, lint, type check, 22 tests, production build and `npm audit` (0 vulnerabilities).
- Docker is not installed on the development Mac, so the images were rehearsed without it. The API image's production-only install migrated a fresh database to head, seeded it and served `/ready` and authorised requests. The worker install loads both Celery tasks. The web standalone server serves pages. `docker build` and the Trivy scan still need to run on a machine with Docker or in GitHub Actions.

## Unreleased: phase 2, CRM vertical slice

All CRM rules that depend on open GBO decisions D2–D5 are provisional defaults. See `docs/decisions/0005-crm-provisional-rules.md`.

### Added
- Migration `0004`:
  - Document number sequences.
  - Organisation, contact and lead fields with normalised match columns.
  - Lead source codes.
  - Activity timing and authorship.
  - `crm.lead_duplicate_matches`.
  - Nine CRM permissions with draft grants.
  - Organisation types widened to the SQL + API union.
- Customer accounts: create, search (name, code, phone, email, GSTIN, contact phone), edit with `If-Match`, owner, status. Contacts (one primary, language preference) and addresses (one default per type).
- Lead capture with duplicate flagging:
  - Exact matching on normalised phone, email, GSTIN and business name, against accounts, their contacts and open leads.
  - Concurrent captures are serialised per match key.
  - Never auto-merges.
  - Numbers `LD/<FY>/<000001>` per Indian financial year.
- Duplicate review (confirm or dismiss, with notes, audited). Confirming an open lead closes the new one as a duplicate; confirming an account links conversion to it.
- Assignment rules:
  - Assigned-records scope.
  - Claim unassigned leads.
  - Only lead-assigners give leads to others.
  - Owners must be able to work leads.
- Status flow with reasons for lost/junk.
- Activity timeline with follow-ups, and a follow-up queue (due today / next 7 days, mine / everyone).
- Lead conversion to a new account plus primary contact, or to an existing account. Re-checks for duplicate accounts first, reuses matching contacts and moves the timeline onto the account.
- Customer 360 (first version): account, contacts, addresses, leads and activity. Sections for later phases are listed as not yet available.
- Web: leads list with fast capture, lead detail (review, update, log activity, convert), follow-ups, customers list with direct create and duplicate override, and the customer 360 page.
- Contract tests for the 13 CRM operations taken from the spec; 10 proposed CRM endpoints documented in `docs/api/openapi-changes.md`.
- Docs: ADR 0005, CRM rows in the role-permission matrix.

### Changed
- Development seed adds `DEV-SALESMGR`. `DEV-SALES` is now limited to assigned records. An existing local database keeps the old company-wide grant for `DEV-SALES` because the seed only inserts; remove it or recreate the database.
- `.stack` layouts constrain their column, so wide tables scroll inside their box on phones instead of widening the page.

## Unreleased: phase 1, platform foundation

### Added
- Monorepo: uv workspace (`apps/api`, `apps/worker`) and Next.js web app (`apps/web`).
- Migrations: `0001` applies GBO's v1 SQL unchanged after a SHA-256 check. `0002` adds the P0 corrections from the spec review: identity-provider link on employees, `row_version` + trigger-maintained `updated_at` on 39 mutable tables, idempotency-key and outbox tables, scoped role grants (company, territory, facility), append-only audit log and stock ledger, audit `event_id` and `deny` action, 101 foreign-key indexes. `0003` seeds 12 draft roles and 16 permissions.
- Authentication: OIDC bearer tokens (JWKS, issuer, audience, MFA via `amr` for Super Admin and Finance) and a development header mode refused in staging and production. Unmapped, inactive and MFA-failed sign-ins are audited.
- Authorisation: permission checks with record scopes; admin and audit permissions only count company-wide.
- API: `/health`, `/ready` (database and migration head), `/me`, `/admin/audit-events`, and proposed admin endpoints for employees and role assignments (see `docs/api/openapi-changes.md`). Error envelope, request IDs, JSON logs, `Idempotency-Key` replay, `ETag`/`If-Match` concurrency.
- Worker: transactional outbox relay with retries and dead-lettering; idempotency-key purge.
- Web: app shell with permission-driven navigation, development sign-in, employees and roles page (create, grant, revoke with confirmation), audit log page, honest placeholders for unbuilt modules, dark mode and phone layout.
- Docker Compose for local development (ports on 127.0.0.1), Dockerfiles, CI with dependency audits and image scanning.
- Docs: spec review, four ADRs, draft role-permission matrix, proposed API additions.
