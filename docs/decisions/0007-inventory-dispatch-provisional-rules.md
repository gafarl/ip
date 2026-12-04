# ADR 0007: Inventory and dispatch rules (phase 4a, provisional)

**Status:** accepted as provisional defaults, 3 December 2026. To be confirmed by GBO (D1, D6, D8).

GBO has not yet answered D8 to D12. The owner chose to build on the safe defaults from the spec review and to split phase 4 in two. This record covers part 4a: facilities, batches, the stock ledger, reservations, adjustments, transfers and dispatches. Shipments, customer delivery confirmation, POD, claims and WhatsApp (D9 to D12) follow in 4b.

## What stock is counted in

- **Variant level (D1).** Stock is counted per product variant in its sales unit (bottles, cans, bags), the same unit orders use. Batches stay at product level: one batch can be filled into several pack sizes.
- **Facilities.** Every movement belongs to one facility. Bins exist in the schema but are not used yet.

## The stock ledger

- `inventory.stock_movements` is append-only (enforced by trigger since migration 0002). Nothing is ever edited or deleted.
- Each movement has a direction, `in` or `out`, which must agree with its type: receipts, transfers in, production output and returns are `in`; issues, transfers out and production consumption are `out`; adjustments can be either.
- On hand = the sum of movements in, minus the sum out, per facility, variant and batch.
- A correction is a new movement (an approved adjustment), never an edit.

## Available stock

- Available = on hand − active reservations.
- Only stock in a **released** batch that has **not expired** is available to reserve or dispatch. Stock in pending, quarantined or rejected batches counts as on hand but is not available.
- For a product that is not batch-tracked, stock is held without a batch.
- Every operation that takes stock out or reserves it locks that facility and variant for the rest of its transaction, so two people cannot reserve the same last units.

## Ways stock changes

| Operation | Who (draft) | Approval |
|---|---|---|
| **Receipt** (opening stock, goods received) | `inventory.stock.receive` | None; a reference or note is required and it is audited |
| **Transfer** between facilities | `inventory.stock.transfer` | None. Out and in are posted together; there is no in-transit state yet |
| **Adjustment** (count difference, damage, write-off) | requested with `inventory.adjustments.request` | **Always** approved by someone else with `inventory.adjustments.approve` (D6 default). The movement is posted on approval |
| **Dispatch issue** | `logistics.dispatches.manage` | Follows the dispatch flow below |

## Batches

- A batch number is unique per product. Batches start as `pending`.
- A quality decision (`released`, `quarantined`, `rejected`) is recorded with who decided, when and a note. Only `released` batches can be reserved or dispatched.
- Expiry is checked against the dispatch date.

## Dispatch flow (D8 default)

`planned` → `picking` → `packed` → `ready` → `dispatched`; `cancelled` from any state before `dispatched`.

- A dispatch is created from a sales order that is `confirmed` or `partially_fulfilled`, for one facility. Partial dispatches are allowed.
- Each line names an order line, a batch (required when the product is batch-tracked) and a quantity. The quantity cannot exceed what is still open on that order line across all dispatches that are not cancelled.
- **Stock is reserved when the dispatch is created** and released if it is cancelled.
- **Stock is issued when the dispatch is marked `dispatched`.** The reservations become `consumed`, issue movements are posted, and the order becomes `partially_fulfilled` or `fulfilled`. This is recorded in the order's status history.
- Status moves forward only; steps may be skipped (a small dispatch can go straight from `planned` to `dispatched`).
- A dispatch cannot be marked `dispatched` while its order is on hold. A `partially_fulfilled` order can be put on hold (a credit stop between part-shipments); releasing it returns it to the status it had before the hold.
- Marking `dispatched` re-checks the batch (still released, not expired on the dispatch date) and on-hand stock, so a batch quarantined after planning blocks the dispatch (409 `BATCH_NOT_USABLE`).
- An order with a dispatch that is not cancelled cannot be cancelled or amended (409 `ORDER_HAS_DISPATCHES`). Cancel the dispatch first.
- Invoice reference and e-way bill number are optional text. The invoice itself comes from Tally (phase 5); no e-way bill thresholds are applied.
- Dispatches are numbered `DS/2026-27/000001`, adjustments `ADJ/2026-27/000001`.

## Scope

- Inventory and dispatch permissions honour **facility**-scoped grants: the person sees and acts only at those facilities.
- Stock levels are not customer data. A grant scoped to a territory or to the person's own records still sees stock at every facility.
- Dispatches are also visible to anyone who can see the sales order (its customer account's territory or owner), so a sales executive can follow their own orders.
- `finance` approves stock adjustments (a second pair of eyes on write-offs) and so is also given `inventory.view` to open the module. Draft grants are in `docs/role-permission-matrix.md`, question 9.

## Not in 4a

Shipments, transporters, vehicles, tracking, delivery confirmation links, POD, claims and WhatsApp (4b); bins; in-transit transfers; production movements (phase 6); stock valuation (Tally stays the book of record).
