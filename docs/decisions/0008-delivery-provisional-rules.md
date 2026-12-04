# ADR 0008: Shipments, delivery confirmation, POD and claims (phase 4b, provisional)

**Status:** accepted as provisional defaults, 3 December 2026. To be confirmed by GBO (D9 to D12).

GBO has not yet answered D9 to D12. The owner chose the safe defaults from the spec review. This record covers part 4b: shipments and manual tracking, the customer's delivery confirmation link, proof of delivery (POD), delivery claims, stored files and the WhatsApp adapter. Part 4a (stock and dispatches) is ADR 0007.

## Shipments (D9 default: one shipment per dispatch)

- A shipment is registered from a dispatch that is already `dispatched`. One shipment per dispatch (partial unique index); a second attempt is 409 `SHIPMENT_EXISTS`.
- The lines are copied from the dispatch and numbered (`line_no`). The customer only ever sees these line numbers, never internal ids.
- Tracking is **manual** only. `tracking_mode = carrier_api` is refused until a transporter integration exists.
- Transporter is free text for now. `transporter_id` exists in the schema but there is no transporters master yet.
- Shipments are numbered `SH/2026-27/000001`, claims `CL/2026-27/000001`.
- Scope follows the dispatch: whoever can see the dispatch (facility grant, or the order's territory or owner) can see its shipment.

## Four separate states

A shipment does not have one status. It has four things that move independently:

| Field | Values | Moved by |
|---|---|---|
| `status` (transport) | `dispatched`, `in_transit`, `delayed`, `exception`, `out_for_delivery`, `delivered`, `returned`, `cancelled` | Tracking events |
| `confirmation_status` | `not_requested`, `requested`, `confirmed`, `discrepancy`, `not_received` | The customer's answer, or staff recording it |
| `pod_status` | `missing`, `pending`, `verified`, `rejected` | POD upload and verification |
| claims | open count | Claims |

- Transport status follows the **latest tracking event by event time** (not by when it was entered), so a back-dated entry slots into place. Events more than 10 minutes in the future are refused.
- "Delivered" from the transporter is not the customer's confirmation. They are kept apart on purpose.
- A customer's "received" answer counts as delivery evidence: if the transport status is not yet delivered, a `delivered` event is added to the timeline.

### Attention flags on the board

`overdue` (past expected delivery, not arrived), `awaiting_confirmation` (delivered, customer has not answered), `discrepancy` (customer reported a difference or non-receipt), `pod_missing` (delivered, no verified or pending POD), `pod_to_verify`, `claim_open` (a claim that is not closed), `ready_to_close`.

### Closing and cancelling

- A shipment closes when it is delivered or returned, its POD is verified (if delivered) and every claim is **closed**. A settled or rejected claim must still be closed first.
- If the customer has not confirmed a complete delivery, closing needs a note.
- Cancelling is only for a shipment registered by mistake: once it has tracking events, confirmations, POD or claims it cannot be cancelled (409 `SHIPMENT_IN_USE`).
- Closing or cancelling revokes any live confirmation link.

## The customer's confirmation link (D10 default)

- Sent by **WhatsApp only**. No OTP (`require_otp: true` is 422 `OTP_NOT_AVAILABLE`). Valid for **72 hours** by default (1 to 336).
- One live link per shipment. Sending a new link revokes the old one. Staff can revoke a link with a reason.
- The link is the credential and works **once**. Opening it records nothing; only a submitted answer counts.
- **The raw token is never stored.** The token is `HMAC(signing_key, "delivery-confirmation:" + token_id)`; only its SHA-256 hash is kept. The worker re-derives the token when it builds the message, so it never appears in the database, the outbox, audit or idempotency records. Access logs already redact token paths.
- Every failure (unknown, expired, used, revoked, shipment closed) returns the same 404, so the link reveals nothing.
- The public endpoints are rate-limited per client (30 requests per 10 minutes, in memory), send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`, and the web page adds `X-Robots-Tag: noindex`. The customer page never looks up a staff session.
- The customer answers: received complete, received with a difference (per line: received and damaged quantities, a reason, and the goods' condition), or not received. The same checks run in the browser and on the server: received cannot exceed sent, damaged cannot exceed received, and "complete" must really be complete.
- Staff may record an answer given by phone or in person. It is marked `staff_recorded` with who recorded it.
- In development and test only, the request response includes `preview_url` so the link can be tried without a phone. It is never stored, and production never returns it.

## WhatsApp (D11 default: adapter with a log-only provider)

- Messages go to the customer's **primary active contact with a WhatsApp number and a recorded opt-in** (or a named contact). No number: 409 `NO_WHATSAPP_CONTACT`; no opt-in: 409 `WHATSAPP_NOT_OPTED_IN`.
- Opt-in is recorded on the contact with who, when and how they agreed. Changing the WhatsApp number clears the opt-in.
- Messages are queued in the outbox (`whatsapp.send`) and sent by the worker. Before sending, the worker re-checks that the link is still live and the opt-in still stands; otherwise the message fails without being sent.
- The only provider is `log`: it logs that a message was **not** sent, with a masked number, never the text. Protected environments refuse the log provider, so nothing pretends to message customers in staging or production.
- Only English draft templates exist (`dispatch_update`, `delivery_confirmation`). Hindi and Gujarati return 422 `TEMPLATE_LANGUAGE_UNAVAILABLE` until GBO supplies approved wording.

## Files and POD

- Uploads use a two-step flow: an upload intent returns a signed URL valid for 15 minutes; the browser PUTs the bytes to it. The server checks the declared size (10 MB maximum), the real type by magic bytes (PDF, JPEG, PNG, WebP only) and records a SHA-256 checksum.
- Downloads need a signed-in user who can see the shipment or claim, and are sent with `X-Content-Type-Options: nosniff` and a sandbox CSP.
- Storage is the local disk (`.data/files`, git-ignored) and is allowed in development and test only. Protected environments refuse it; object storage with malware scanning is still to be chosen. `scan_status` is `not_scanned` for now.
- POD types: signed POD, delivery photo, lorry receipt, e-way bill, other. A POD is verified or rejected (with a reason) by someone **other than the uploader** (403 `SELF_VERIFICATION`).

## Claims (D12 default: decision only)

`open` → `under_review` → `approved` or `rejected`; `approved` → `settled` (with a settlement reference); `rejected` or `settled` → `closed`. An open or under-review claim can also be closed directly with a reason.

- Raised from a shipment, in INR only. Evidence files can be attached.
- Decided by someone **other than the person who raised it** (403 `SELF_APPROVAL`). Approval needs a resolution (credit note, replacement, refund, write-off, no action); rejection has no resolution or amount.
- **GBO-IP records the decision only.** Credit notes, refunds and write-offs are made in Tally, and their reference is noted as the settlement. Nothing is posted to accounts from here.

## Permissions (draft grants, see `docs/role-permission-matrix.md`)

| Permission | Granted to |
|---|---|
| `logistics.shipments.read` | dispatch_logistics, warehouse_operator, sales_manager, sales_executive, finance, executive, auditor, export_manager |
| `logistics.shipments.manage` | dispatch_logistics |
| `logistics.customer.notify` | dispatch_logistics, sales_manager |
| `logistics.pod.manage` | dispatch_logistics, warehouse_operator |
| `logistics.pod.verify` | sales_manager, finance |
| `logistics.claims.raise` | dispatch_logistics, sales_manager, export_manager |
| `logistics.claims.decide` | sales_manager, finance |

`finance` also gets `logistics.view` so it can open the module (it lands on Shipments, not Dispatches).

## Not in 4b (gaps to close before production)

- A real WhatsApp Business provider (BSP), approved templates, and Hindi and Gujarati wording.
- OTP or verified-WhatsApp confirmation, if GBO wants more than a one-time link.
- Object storage with malware scanning for uploaded files.
- A shared rate limiter (the in-memory one is per process).
- A transporters master and carrier tracking integrations; delivery-status webhooks from the WhatsApp provider.
- Showing shipments and claims on the customer 360 page (they are reached from each order for now).
