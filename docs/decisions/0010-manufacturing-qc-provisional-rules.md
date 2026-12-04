# ADR 0010: Manufacturing and quality control rules (phase 6a, provisional)

**Status:** accepted as provisional defaults, 3 December 2026. To be confirmed by GBO.

The owner chose to split phase 6: **6a** (this record) covers BOMs, production orders, QC tests and batch genealogy. **6b**, agronomy farms, cases and reviewed recommendations, waits for D14 (agronomy review policy; spec review default: all recommendations require review). No agronomy code or tables are added here.

GBO has not supplied products, formulations, QC specifications or thresholds. Nothing below invents them: BOM contents and QC limits are entered by GBO's people, and tests use made-up data.

## Bills of materials

- A BOM makes a quantity of one **product variant** and lists input variants with quantities, all in each variant's sales unit (same basis as D1/ADR 0007).
- Versions are `v1`, `v2`… per output variant. A BOM starts as a **draft**, editable by `manufacturing.boms.manage`.
- **Approval needs a different person** than the author (`SELF_APPROVAL`; also a database check). Approved BOMs cannot be edited: write a new version. An approved BOM can be **retired**, with a reason; it then cannot start new orders, and a planned order whose BOM is retired cannot be released.

## Production orders

`planned` → `released` → `in_progress` → `completed`; `cancelled` from `planned` or `released` only (once materials are issued, stock has moved, so the order must be completed; a correction is a stock adjustment).

- Created from an **approved** BOM at a facility of type `manufacturing` or `combined` the person has access to. Numbered `PR/2026-27/000001`.
- Required materials = BOM quantity × planned quantity ÷ BOM output quantity.
- **Issue materials** posts a `production_out` movement per line at the order's facility, linked to the order. Batch-tracked inputs need a **released, unexpired** batch (ADR 0007); stock is checked under the same facility/variant lock as other stock operations. Issuing may exceed the required quantity: GBO has not set a tolerance, so none is enforced, and the order shows needed versus issued.
- **Complete** needs every BOM line to have some material issued. It creates the output batch as `pending` (batch-tracked products), posts a `production_in` movement for the actual output, and records who completed it. The output counts as on hand but is **not available** until released.
- Cancelling and releasing check the same facility-scoped permission (`manufacturing.production.manage`); reads follow facility scope.

## QC and batch release

- QC tests are recorded per batch with a parameter, optional limits, a numeric or text result and a pass/fail outcome. **There are no preset specifications**; the tester enters the limits that apply. If a numeric result and limits are both given, the outcome must agree (422 otherwise).
- Tests are **append-only**. A correction is a new test of the same parameter; the latest per parameter counts.
- **Release gate:** a batch produced by a production order can be released (`POST /batches/{id}/quality`) only when it has at least one test and the latest result for every parameter is a pass (`QC_REQUIRED`, `QC_FAILED`), and not by the person who completed the order (`SELF_RELEASE`). Quarantine and reject are not gated. Batches from receipts or opening stock are not affected.
- A failing test on an already released batch does not quarantine it automatically; the QC person quarantines it. Revisit if GBO wants automatic holds.
- Releasing still needs `inventory.batches.quality` (ADR 0007); recording tests needs `manufacturing.qc.record`.

## Genealogy

`GET /batches/{id}/genealogy` returns the order that made the batch with its input batches (backward), and the orders that consumed it (forward), for recall tracing. It covers only what the ledger recorded through production orders.

## Not built

By-products, scrap and yield variance rules, partial completion, labour and machine time, costing (TallyPrime stays the book of record), BOM alternates, and outbox events or worker handlers for production (nothing consumes them yet).

## Questions for GBO

Should QC be its own role? Who approves BOMs? Is there a tolerance for over-issuing materials, or a yield range that needs a reason? Should a failed test auto-quarantine a released batch? Which QC parameters and limits apply to which products (to preset them)?
