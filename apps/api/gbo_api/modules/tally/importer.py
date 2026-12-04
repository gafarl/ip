"""Import uploaded `gbo.tally.v1` batches into snapshots (outbox topic tally.import).

PROVISIONAL until D13: tested with fictional records only, never against GBO's real Tally data.

- Ledgers are upserted by Tally GUID. A new ledger is listed as unmapped, or suggested when
  exactly one customer has the same GSTIN or the same name. Nothing is mapped automatically:
  a person confirms each mapping.
- Vouchers (sales invoices, receipts, credit notes) are keyed on the Tally GUID. An unchanged
  voucher is left alone; a changed one supersedes the current row, so history is kept.
- Outstanding bills are stored per sync run as of the date the connector reports.
- A record that fails validation becomes a sync error and the run ends `partial`.
- Control totals sent by the connector are compared with what was imported.

Nothing is written back to TallyPrime.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.tally.models import (
    CreditNoteSnapshot,
    InvoiceSnapshot,
    LedgerMap,
    OutstandingSnapshot,
    PayloadBatch,
    ReceiptAllocation,
    ReceiptSnapshot,
    ReconciliationResult,
    SyncError,
    SyncRun,
)
from gbo_api.modules.tally.records import (
    RECORD_MODELS,
    CreditNoteRecord,
    LedgerRecord,
    OutstandingRecord,
    ReceiptRecord,
    SalesInvoiceRecord,
    record_key,
)
from gbo_api.shared import outbox
from gbo_api.shared.numbering import financial_year

logger = logging.getLogger("gbo.tally")
_ORDER = {"ledgers": 0, "sales_invoices": 1, "receipts": 2, "credit_notes": 3, "outstanding": 4}


@dataclass
class _Totals:
    count: int = 0
    amount: Decimal | None = None

    def add(self, amount: Decimal | None) -> None:
        self.count += 1
        if amount is not None:
            self.amount = (self.amount or Decimal(0)) + amount


@dataclass
class _Context:
    session: Session
    run: SyncRun
    orgs_by_guid: dict[str, uuid.UUID] = field(default_factory=dict)
    orgs_by_name: dict[str, uuid.UUID] = field(default_factory=dict)
    seen: set[tuple[str, str]] = field(default_factory=set)
    totals: dict[str, _Totals] = field(default_factory=dict)
    created: int = 0
    updated: int = 0
    rejected: int = 0
    read: int = 0

    def error(self, record_type: str, key: str | None, code: str, message: str) -> None:
        self.session.add(
            SyncError(
                sync_run_id=self.run.id,
                record_type=record_type,
                external_record_key=key,
                error_code=code,
                error_message=message,
            )
        )
        self.rejected += 1

    def organisation_for(self, ledger_guid: str | None, ledger_name: str) -> uuid.UUID | None:
        if ledger_guid:
            return self.orgs_by_guid.get(ledger_guid)
        return self.orgs_by_name.get(ledger_name.lower())


def content_hash(record: Any) -> str:
    data = record.model_dump(mode="json")
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _describe(exc: ValidationError) -> str:
    """Field names and reasons only: never echo the rejected values."""
    parts = [
        f"{'.'.join(str(p) for p in e.get('loc', ())) or 'record'}: {e.get('msg', 'invalid')}"
        for e in exc.errors()[:3]
    ]
    return "; ".join(parts)[:1000]


# --- ledgers ------------------------------------------------------------------------------
def suggest(session: Session, ledger: LedgerMap) -> None:
    """Suggest a customer only when exactly one matches; never confirm automatically."""
    if ledger.mapping_status in ("confirmed", "ignored"):
        return
    match: uuid.UUID | None = None
    reason: str | None = None
    if ledger.gstin:
        ids = session.scalars(
            select(Organisation.id).where(func.upper(Organisation.gstin) == ledger.gstin).limit(2)
        ).all()
        if len(ids) == 1:
            match, reason = ids[0], "Same GSTIN"
    if match is None:
        name = ledger.tally_ledger_name.strip().lower()
        ids = session.scalars(
            select(Organisation.id)
            .where(
                or_(
                    func.lower(Organisation.legal_name) == name,
                    func.lower(Organisation.display_name) == name,
                )
            )
            .limit(2)
        ).all()
        if len(ids) == 1:
            match, reason = ids[0], "Same name"
    ledger.suggested_organisation_id = match
    ledger.suggestion_reason = reason
    ledger.mapping_status = "suggested" if match else "unmapped"


def _ledger(ctx: _Context, rec: LedgerRecord) -> None:
    session = ctx.session
    ledger = session.scalars(
        select(LedgerMap).where(
            LedgerMap.tally_company_id == ctx.run.tally_company_id, LedgerMap.tally_guid == rec.guid
        )
    ).first()
    values = {
        "tally_ledger_name": rec.name,
        "parent_group": rec.parent_group,
        "gstin": rec.gstin,
        "tally_master_id": rec.master_id,
    }
    if ledger is None:
        ledger = LedgerMap(
            tally_company_id=ctx.run.tally_company_id,
            tally_guid=rec.guid,
            mapping_status="unmapped",
            **values,
        )
        session.add(ledger)
        ctx.created += 1
    elif any(getattr(ledger, k) != v for k, v in values.items()):
        for k, v in values.items():
            setattr(ledger, k, v)
        ctx.updated += 1
    ledger.last_synced_at = func.now()
    suggest(session, ledger)
    session.flush()


# --- vouchers -------------------------------------------------------------------------------
def _voucher(
    ctx: _Context,
    model: Any,
    rec: SalesInvoiceRecord | ReceiptRecord | CreditNoteRecord,
    values: dict[str, Any],
    after: Callable[[Any], None] | None = None,
) -> None:
    session = ctx.session
    digest = content_hash(rec)
    current = session.scalars(
        select(model)
        .where(
            model.tally_company_id == ctx.run.tally_company_id,
            model.tally_guid == rec.guid,
            model.superseded_at.is_(None),
        )
        .with_for_update()
    ).first()
    if current is not None and current.content_hash == digest:
        return
    if current is not None:
        current.superseded_at = func.now()
        session.flush()
        ctx.updated += 1
    else:
        ctx.created += 1
    row = model(
        tally_company_id=ctx.run.tally_company_id,
        tally_guid=rec.guid,
        voucher_type=rec.voucher_type,
        financial_year=financial_year(rec.voucher_date),
        party_ledger_guid=rec.party_ledger_guid,
        party_ledger_name=rec.party_ledger_name,
        organisation_id=ctx.organisation_for(rec.party_ledger_guid, rec.party_ledger_name),
        is_cancelled=rec.is_cancelled,
        content_hash=digest,
        source_run_id=ctx.run.id,
        **values,
    )
    session.add(row)
    session.flush()
    if after is not None:
        after(row)


def _invoice(ctx: _Context, rec: SalesInvoiceRecord) -> None:
    _voucher(
        ctx,
        InvoiceSnapshot,
        rec,
        {
            "invoice_number": rec.voucher_number,
            "invoice_date": rec.voucher_date,
            "due_date": rec.due_date,
            "invoice_amount": rec.amount,
            "reference": rec.reference,
        },
    )


def _receipt(ctx: _Context, rec: ReceiptRecord) -> None:
    def allocate(row: ReceiptSnapshot) -> None:
        for a in rec.allocations:
            ctx.session.add(
                ReceiptAllocation(
                    receipt_snapshot_id=row.id, bill_reference=a.bill_reference, amount=a.amount
                )
            )

    _voucher(
        ctx,
        ReceiptSnapshot,
        rec,
        {
            "voucher_number": rec.voucher_number,
            "voucher_date": rec.voucher_date,
            "amount": rec.amount,
            "reference_invoice_number": (
                rec.allocations[0].bill_reference if len(rec.allocations) == 1 else None
            ),
        },
        allocate,
    )


def _credit_note(ctx: _Context, rec: CreditNoteRecord) -> None:
    _voucher(
        ctx,
        CreditNoteSnapshot,
        rec,
        {
            "voucher_number": rec.voucher_number,
            "voucher_date": rec.voucher_date,
            "amount": rec.amount,
            "against_bill_reference": rec.against_bill_reference,
            "reference": rec.reference,
        },
    )


def _outstanding(ctx: _Context, rec: OutstandingRecord) -> None:
    ctx.session.add(
        OutstandingSnapshot(
            tally_company_id=ctx.run.tally_company_id,
            sync_run_id=ctx.run.id,
            as_of_date=rec.as_of_date,
            party_ledger_guid=rec.party_ledger_guid,
            party_ledger_name=rec.party_ledger_name,
            organisation_id=ctx.orgs_by_guid.get(rec.party_ledger_guid),
            bill_reference=rec.bill_reference,
            bill_date=rec.bill_date,
            due_date=rec.due_date,
            original_amount=rec.original_amount,
            pending_amount=rec.pending_amount,
        )
    )
    ctx.created += 1


def _identity(record_type: str, rec: Any) -> str:
    if record_type == "outstanding":
        return f"{rec.party_ledger_guid}/{rec.bill_reference}"
    return str(rec.guid)


def _amount(record_type: str, rec: Any) -> Decimal | None:
    if record_type == "ledgers":
        return None
    if record_type == "outstanding":
        return rec.pending_amount  # type: ignore[no-any-return]
    return rec.amount  # type: ignore[no-any-return]


_HANDLERS: dict[str, Callable[[_Context, Any], None]] = {
    "ledgers": _ledger,
    "sales_invoices": _invoice,
    "receipts": _receipt,
    "credit_notes": _credit_note,
    "outstanding": _outstanding,
}


def _load_mappings(ctx: _Context) -> None:
    rows = ctx.session.execute(
        select(LedgerMap.tally_guid, LedgerMap.tally_ledger_name, LedgerMap.organisation_id).where(
            LedgerMap.tally_company_id == ctx.run.tally_company_id,
            LedgerMap.mapping_status == "confirmed",
        )
    ).all()
    for guid, name, org in rows:
        if guid:
            ctx.orgs_by_guid[guid] = org
        ctx.orgs_by_name[name.lower()] = org


def _reconcile(ctx: _Context, control_totals: list[dict[str, Any]]) -> int:
    expected = {t["record_type"]: t for t in control_totals}
    mismatches = 0
    for record_type in sorted(ctx.run.data_scope, key=lambda t: _ORDER.get(t, 9)):
        actual = ctx.totals.get(record_type, _Totals())
        control = expected.get(record_type)
        if control is None:
            status = "not_checked"
            exp_count, exp_amount = None, None
        else:
            exp_count = int(control["count"])
            exp_amount = Decimal(control["amount"]) if control.get("amount") is not None else None
            same_amount = exp_amount is None or exp_amount == (actual.amount or Decimal(0))
            status = "matched" if exp_count == actual.count and same_amount else "mismatch"
        mismatches += status == "mismatch"
        ctx.session.add(
            ReconciliationResult(
                sync_run_id=ctx.run.id,
                record_type=record_type,
                expected_count=exp_count,
                actual_count=actual.count,
                expected_amount=exp_amount,
                actual_amount=actual.amount,
                status=status,
            )
        )
    return mismatches


def import_run(
    session: Session,
    run_id: uuid.UUID,
    *,
    connector_status: str = "succeeded",
    control_totals: list[dict[str, Any]] | None = None,
) -> SyncRun | None:
    run = session.get(SyncRun, run_id, with_for_update=True)
    if run is None or run.status != "running":
        return run  # already imported, cancelled or failed: nothing to do
    ctx = _Context(session=session, run=run)
    _load_mappings(ctx)
    batches = session.scalars(
        select(PayloadBatch).where(
            PayloadBatch.sync_run_id == run.id, PayloadBatch.purged_at.is_(None)
        )
    ).all()
    batches = sorted(
        batches, key=lambda b: (_ORDER.get((b.payload or {}).get("record_type", ""), 9), b.batch_no)
    )
    for batch in batches:
        record_type = str((batch.payload or {}).get("record_type"))
        model = RECORD_MODELS[record_type]
        for raw in (batch.payload or {}).get("records", []):
            ctx.read += 1
            key = record_key(record_type, raw)
            try:
                rec = model.model_validate(raw)
            except ValidationError as exc:
                ctx.error(record_type, key, "INVALID_RECORD", _describe(exc))
                continue
            identity = (record_type, _identity(record_type, rec))
            if identity in ctx.seen:
                ctx.error(record_type, key, "DUPLICATE_RECORD", "Sent twice in this sync run.")
                continue
            ctx.seen.add(identity)
            _HANDLERS[record_type](ctx, rec)
            ctx.totals.setdefault(record_type, _Totals()).add(_amount(record_type, rec))
    mismatches = _reconcile(ctx, control_totals or [])
    session.flush()

    run.records_read = ctx.read
    run.records_created = ctx.created
    run.records_updated = ctx.updated
    run.records_rejected += ctx.rejected
    run.error_count += ctx.rejected
    problems = []
    if run.records_rejected:
        problems.append(f"{run.records_rejected} record(s) rejected")
    if mismatches:
        problems.append(f"{mismatches} reconciliation mismatch(es)")
    if connector_status == "partial":
        problems.append("the connector reported a partial export")
    run.status = "partial" if problems else "succeeded"
    run.error_summary = "; ".join(problems) or None
    run.completed_at = func.now()
    session.flush()
    session.refresh(run)
    audit.record(
        session,
        entity="integration.tally_sync_runs",
        action="status_change",
        record_id=run.id,
        actor_employee_id=None,
        actor_type="integration",
        new={
            "status": run.status,
            "records_read": run.records_read,
            "records_created": run.records_created,
            "records_updated": run.records_updated,
            "records_rejected": run.records_rejected,
        },
    )
    logger.info(
        "Tally import finished",
        extra={"fields": {"sync_run_id": str(run.id), "status": run.status}},
    )
    return run


def outbox_handler() -> outbox.Handler:
    """Outbox handler for topic tally.import; runs in the relay's own transaction."""

    def handle(message: outbox.OutboxMessage) -> None:
        session = Session.object_session(message)
        assert session is not None
        payload = message.payload
        import_run(
            session,
            uuid.UUID(payload["sync_run_id"]),
            connector_status=payload.get("connector_status", "succeeded"),
            control_totals=payload.get("control_totals") or [],
        )

    return handle


def purge_payloads(session: Session) -> int:
    """Drop uploaded raw payloads past their purge date; the batch row stays as a record."""
    batches = session.scalars(
        select(PayloadBatch)
        .where(PayloadBatch.purged_at.is_(None), PayloadBatch.purge_after < func.now())
        .with_for_update(skip_locked=True)
    ).all()
    for batch in batches:
        batch.payload = None
        batch.purged_at = func.now()
    session.flush()
    return len(batches)
