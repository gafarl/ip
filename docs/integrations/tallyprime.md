# TallyPrime integration

How GBO-IP gets data from TallyPrime. The decisions and their status are in `docs/decisions/0009-tally-integration-core.md`. Running the connector is covered in `docs/runbooks/tally-connector.md`.

> **Status:** the safe core is built and tested with made-up data only. Reading GBO's real Tally is not built yet. It waits on inspecting the installation (D13). Every screen that shows imported data says so.

## Shape

```
 Office network                                 Cloud
 ┌──────────────────────────────┐               ┌─────────────────────────────────┐
 │ TallyPrime (port 9000,       │               │ GBO-IP API                      │
 │ local only, never exposed)   │               │  /tally/connector/*  (machine)  │
 │        ▲                     │   outbound    │  /tally/*            (staff)    │
 │        │ local HTTP          │   HTTPS only  │        │ outbox: tally.import   │
 │ gbo-tally-connector ─────────┼──────────────►│        ▼                        │
 │ (Windows PC, own credential) │               │ worker → snapshots, mapping,    │
 └──────────────────────────────┘               │          reconciliation         │
                                                └─────────────────────────────────┘
```

1. Someone in finance requests a sync: the company, which data types, dates and mode. This creates a **sync run** and one **connector job**.
2. The connector polls about once a minute: heartbeat, then `jobs/next`. It leases the job.
3. It reads the requested data, converts it to `gbo.tally.v1` records, and uploads them in batches.
4. It reports the result with **control totals**: how many records of each type it read, and their total amount.
5. The worker imports the batches into snapshots, records errors and writes the reconciliation.

## Data kept

| Table | What | History |
|---|---|---|
| `integration.tally_ledger_maps` | Every ledger seen, with its customer mapping | Updated in place; mapping changes are audited |
| `finance.invoice_snapshots` | Sales invoices | One current row per GUID; changed vouchers keep their old rows |
| `finance.receipt_snapshots` + `receipt_allocations` | Receipts and the bills they settle | As above |
| `finance.credit_note_snapshots` | Credit notes | As above |
| `finance.outstanding_snapshots` | Unpaid bills, as of a date | One set per sync run; the latest is shown |
| `integration.tally_payload_batches` | Raw uploads | Payload deleted after 30 days; hash and counts kept |
| `integration.tally_reconciliation_results` | Control totals against what was imported | Per run |

## Screens (Finance & Tally)

- **Tally sync:** connectors and their health, companies and how fresh their data is, the request form, and the list of runs.
- **Run detail:** status, counts, "does it add up?", errors (which can be marked resolved), and the uploaded batches.
- **Ledger mapping:** confirm suggestions, choose a customer, remove a mapping, or mark a ledger as not a customer.
- **Invoices & receipts:** current vouchers, searchable, optionally including cancelled ones.
- **Outstanding:** unpaid bills from the latest sync, with an overdue filter.
- **Dispatch check:** each dispatch's invoice number compared with Tally.

## Open questions for GBO (D13)

- Which TallyPrime version and edition is installed, and on which PC? Is it always on during working hours?
- Which companies are there, and which financial years?
- Which voucher types are used for sales, receipts and credit notes? Are there custom ones?
- Does voucher numbering restart each financial year?
- Which ledger groups hold customers? Can one customer have several ledgers, for example per branch?
- How do dispatch documents refer to the Tally invoice: the number, the date, or both?
- How long should snapshots and their history be kept?
