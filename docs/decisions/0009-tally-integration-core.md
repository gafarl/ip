# ADR 0009: TallyPrime integration core (phase 5, provisional)

**Status:** accepted for the safe core, 3 December 2026. Parsing, snapshots and reconciliation are **provisional** until GBO's real TallyPrime installation is inspected (D13).

The owner chose to build the safe core now: the parts that do not depend on how GBO's Tally is set up. Nothing here has been run against GBO's Tally or its data. All tests use made-up records.

## Fixed rules

- **TallyPrime stays the book of record.** GBO-IP keeps read-only snapshots of what Tally reports. It never writes to Tally and keeps no ledger of its own. Claim settlements (ADR 0008) only note the Tally reference.
- **Tally's port is never exposed.** A small connector runs on the office PC next to TallyPrime and only makes outbound HTTPS calls to the GBO-IP API. The API never connects to Tally. The connector refuses a Tally address outside this PC or the office network (loopback and the RFC 1918 ranges only).
- **The connector runs no commands from the server.** It knows two job types, `test_connection` and `export_tally_data`. Their payloads say *what* to read (company, data types, dates, mode), never *how*: no queries, XML or scripts. An unknown job type is refused and reported as failed.
- **The connector has its own credential**, never an employee's.

## The connector protocol

| Step | Call | Notes |
|---|---|---|
| Heartbeat | `POST /tally/connector/heartbeat` | Version, online or degraded, the company names it sees, small diagnostics (8 KB at most). The body's `connector_id` must match the credential. |
| Fetch work | `GET /tally/connector/jobs/next` | Leases the oldest queued job for 15 minutes, or returns `{"job": null}`. |
| Upload | `POST /tally/connector/jobs/{id}/batches` | One batch of `gbo.tally.v1` records (2,000 at most). Resending the same batch is a no-op; a different batch with the same number is 409. Each upload extends the lease. |
| Report | `POST /tally/connector/jobs/{id}/result` | Status, counts, errors and **control totals** (count and amount per data type). A repeated result changes nothing. |

- A lease that runs out puts the job back in the queue. After 3 tries the sync fails.
- Cancelling a sync, or revoking the connector, stops further uploads (409 `JOB_NOT_LEASED`).

### Credentials

- Shown **once**, when registered or rotated. Only a SHA-256 hash is stored, and responses that carry it are `no-store`. Format: `gtc_` followed by 43 random characters.
- Rotation keeps the old credential working for **24 hours** so the PC can be updated.
- Revocation stops both credentials at once and cancels the connector's queued work.
- Every refused credential is written to the audit log.

## The record format: `gbo.tally.v1`

This is GBO-IP's own format, not Tally's. The connector converts what TallyPrime returns into it. How the connector reads TallyPrime is **not built**: it is decided after D13. Until then the connector can do two things:
- check that something answers on Tally's port;
- export from fictional fixture files.

| Type | Key | Main fields |
|---|---|---|
| `ledgers` | `guid` | name, parent group, GSTIN |
| `sales_invoices` | `guid` | voucher type, number, date, party ledger, amount, due date, cancelled |
| `receipts` | `guid` | as above, plus allocations to bills |
| `credit_notes` | `guid` | as above, plus the bill it is against |
| `outstanding` | party ledger + bill | as-of date, bill date, due date, original and pending amount |

- **Everything is keyed on Tally's GUID.** Voucher numbers restart each financial year, so they are never a key on their own. The financial year (April to March) is worked out from the voucher date.
- The spec's broad `vouchers` scope is not offered. Each voucher kind is requested by name, so nothing is read that is not needed.

## Import (worker, outbox topic `tally.import`)

- Records are validated one by one. A bad record becomes a sync error with the field names and reasons, never the values, and the run ends `partial`.
- **Ledgers** are upserted by GUID.
- **Vouchers** keep history. An unchanged voucher (same content hash) is left alone. A changed one supersedes the current row. Only one current row per company and GUID is allowed (partial unique index).
- **Outstanding bills** are stored per sync run. Reports use the latest finished run.
- **Reconciliation:** for each requested data type, the connector's control totals are compared with what was imported. The result is `matched`, `mismatch` or `not_checked` (no totals sent).
- **Raw uploads** are kept for 30 days for troubleshooting, then deleted (`purge_payloads`). The batch record and its hash stay.

## Ledger to customer mapping (D13 default: many ledgers may map to one customer)

- A new ledger is **unmapped**. It is **suggested** only when exactly one customer has the same GSTIN, or else the same name.
- A person confirms each mapping. Nothing is mapped automatically.
- Confirming or changing a mapping re-links the current invoices, receipts, credit notes and outstanding bills of that ledger. A ledger can be marked "not a customer".
- One customer may have several ledgers.

## Dispatch check (provisional)

Each dispatched consignment's `invoice_reference` is compared with current Tally invoices, ignoring case and spaces. The results are:
- matched;
- not found in Tally;
- cancelled in Tally;
- different customer (the invoice's ledger is mapped to someone else);
- no invoice number on the dispatch.

GBO has not yet said how its dispatch documents refer to Tally invoices.

## Permissions (company-wide only; draft grants in `docs/role-permission-matrix.md`)

| Permission | Granted to |
|---|---|
| `tally.read` | super_admin, finance, executive, auditor |
| `tally.sync.request` | super_admin, finance |
| `tally.mapping.manage` | super_admin, finance |
| `tally.connectors.manage` | super_admin |

Imported finance data is not split by territory or owner. Sales roles do not see it in this phase.

## Schema (migration 0008)

**New tables:**
- `integration.tally_connectors`
- `integration.tally_connector_jobs`
- `integration.tally_payload_batches`
- `integration.tally_reconciliation_results`
- `finance.receipt_allocations`
- `finance.credit_note_snapshots`
- `finance.outstanding_snapshots`

**Changes to existing tables:**
- **Sync runs:** use the API's statuses plus `cancelled`, and store the request (scope, mode, dates, who asked).
- **Companies:** record their connector and approved data types. Only one company can be primary.
- **Ledger maps:** `organisation_id` may be empty, and each map gains a status and a suggestion.
- **Voucher maps and invoice and receipt snapshots:** keyed on GUID and financial year. The old voucher-number keys are dropped.
- **Sync errors:** can be resolved, with who resolved them and a note.

## Still to do before real use (D13)

1. Inspect GBO's TallyPrime: version, Windows host, company names and GUIDs, voucher types in use, whether numbering resets each year, ledger groups for customers, and how many ledgers each customer has.
2. Build and test the TallyPrime reader against that install, using a copy of the company where possible, and confirm the `gbo.tally.v1` mapping field by field.
3. Decide what `incremental` means (Tally's alteration IDs or dates) and how `full_reconciliation` marks vouchers deleted in Tally.
4. Package the connector as a Windows service, store its credential safely, and choose a schedule.
5. Agree retention for snapshots and history, and whether sales roles should see their customers' outstanding.
