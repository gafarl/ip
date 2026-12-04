"""Read-only views of what was imported from TallyPrime, and the dispatch-to-invoice check.

All of it is PROVISIONAL until D13: it is built and tested on fictional data only. These are
snapshots of TallyPrime, the book of record; nothing here is a ledger of its own.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from gbo_api.modules.logistics.models import Dispatch
from gbo_api.modules.sales.models import SalesOrder
from gbo_api.modules.tally.models import (
    CreditNoteSnapshot,
    InvoiceSnapshot,
    OutstandingSnapshot,
    ReceiptAllocation,
    ReceiptSnapshot,
    SyncRun,
)
from gbo_api.modules.tally.schemas import (
    AllocationOut,
    CreditNoteOut,
    DispatchInvoiceRow,
    InvoiceOut,
    OutstandingOut,
    ReceiptOut,
    TallyMoney,
)
from gbo_api.modules.tally.service import org_refs
from gbo_api.shared.numbering import BUSINESS_TZ
from gbo_api.shared.pagination import PageParams


def money(amount: Decimal, currency: str = "INR") -> TallyMoney:
    return TallyMoney(amount=f"{amount:.2f}", currency=currency.strip())


def _filters(
    model: Any,
    company_id: uuid.UUID | None,
    organisation_id: uuid.UUID | None,
    number_col: Any,
    q: str | None,
    include_cancelled: bool,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [model.superseded_at.is_(None)]
    if company_id:
        conditions.append(model.tally_company_id == company_id)
    if organisation_id:
        conditions.append(model.organisation_id == organisation_id)
    if not include_cancelled:
        conditions.append(model.is_cancelled.is_(False))
    if q:
        like = f"%{q.lower()}%"
        conditions.append(
            or_(func.lower(number_col).like(like), func.lower(model.party_ledger_name).like(like))
        )
    return conditions


def _page(
    session: Session,
    model: Any,
    conditions: list[ColumnElement[bool]],
    order: Sequence[Any],
    page: PageParams,
) -> tuple[list[Any], int]:
    total = session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
    rows = session.scalars(
        select(model).where(*conditions).order_by(*order).offset(page.offset).limit(page.page_size)
    ).all()
    return list(rows), total


# --- invoices ---------------------------------------------------------------------------------
def invoices_out(session: Session, rows: Sequence[InvoiceSnapshot]) -> list[InvoiceOut]:
    orgs = org_refs(session, [r.organisation_id for r in rows])
    return [
        InvoiceOut(
            id=r.id,
            tally_company_id=r.tally_company_id,
            tally_guid=r.tally_guid,
            voucher_type=r.voucher_type,
            invoice_number=r.invoice_number,
            invoice_date=r.invoice_date,
            financial_year=r.financial_year,
            due_date=r.due_date,
            party_ledger_name=r.party_ledger_name,
            organisation=orgs.get(r.organisation_id) if r.organisation_id else None,
            amount=money(r.invoice_amount, r.currency_code),
            reference=r.reference,
            is_cancelled=r.is_cancelled,
            snapshot_at=r.snapshot_at,
            source_run_id=r.source_run_id,
        )
        for r in rows
    ]


def list_invoices(
    session: Session,
    page: PageParams,
    *,
    company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: str | None = None,
    include_cancelled: bool = False,
) -> tuple[list[InvoiceSnapshot], int]:
    m = InvoiceSnapshot
    conditions = _filters(m, company_id, organisation_id, m.invoice_number, q, include_cancelled)
    return _page(session, m, conditions, (m.invoice_date.desc(), m.invoice_number), page)


# --- receipts ---------------------------------------------------------------------------------
def receipts_out(session: Session, rows: Sequence[ReceiptSnapshot]) -> list[ReceiptOut]:
    orgs = org_refs(session, [r.organisation_id for r in rows])
    allocations: dict[uuid.UUID, list[AllocationOut]] = {}
    for a in session.scalars(
        select(ReceiptAllocation)
        .where(ReceiptAllocation.receipt_snapshot_id.in_([r.id for r in rows]))
        .order_by(ReceiptAllocation.bill_reference)
    ):
        allocations.setdefault(a.receipt_snapshot_id, []).append(
            AllocationOut(bill_reference=a.bill_reference, amount=money(a.amount))
        )
    return [
        ReceiptOut(
            id=r.id,
            tally_company_id=r.tally_company_id,
            tally_guid=r.tally_guid,
            voucher_type=r.voucher_type,
            voucher_number=r.voucher_number,
            voucher_date=r.voucher_date,
            financial_year=r.financial_year,
            party_ledger_name=r.party_ledger_name,
            organisation=orgs.get(r.organisation_id) if r.organisation_id else None,
            amount=money(r.amount, r.currency_code),
            allocations=allocations.get(r.id, []),
            is_cancelled=r.is_cancelled,
            snapshot_at=r.snapshot_at,
        )
        for r in rows
    ]


def list_receipts(
    session: Session,
    page: PageParams,
    *,
    company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: str | None = None,
    include_cancelled: bool = False,
) -> tuple[list[ReceiptSnapshot], int]:
    m = ReceiptSnapshot
    conditions = _filters(m, company_id, organisation_id, m.voucher_number, q, include_cancelled)
    return _page(session, m, conditions, (m.voucher_date.desc(), m.voucher_number), page)


# --- credit notes -------------------------------------------------------------------------------
def credit_notes_out(session: Session, rows: Sequence[CreditNoteSnapshot]) -> list[CreditNoteOut]:
    orgs = org_refs(session, [r.organisation_id for r in rows])
    return [
        CreditNoteOut(
            id=r.id,
            tally_company_id=r.tally_company_id,
            tally_guid=r.tally_guid,
            voucher_type=r.voucher_type,
            voucher_number=r.voucher_number,
            voucher_date=r.voucher_date,
            financial_year=r.financial_year,
            party_ledger_name=r.party_ledger_name,
            organisation=orgs.get(r.organisation_id) if r.organisation_id else None,
            amount=money(r.amount, r.currency_code),
            against_bill_reference=r.against_bill_reference,
            reference=r.reference,
            is_cancelled=r.is_cancelled,
            snapshot_at=r.snapshot_at,
        )
        for r in rows
    ]


def list_credit_notes(
    session: Session,
    page: PageParams,
    *,
    company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: str | None = None,
    include_cancelled: bool = False,
) -> tuple[list[CreditNoteSnapshot], int]:
    m = CreditNoteSnapshot
    conditions = _filters(m, company_id, organisation_id, m.voucher_number, q, include_cancelled)
    return _page(session, m, conditions, (m.voucher_date.desc(), m.voucher_number), page)


# --- outstanding ------------------------------------------------------------------------------
def latest_outstanding_run(session: Session, company_id: uuid.UUID | None) -> SyncRun | None:
    """The latest finished run that brought outstanding bills (for one company, or any)."""
    query = select(SyncRun).where(
        SyncRun.status.in_(("succeeded", "partial")),
        SyncRun.data_scope.any("outstanding"),  # type: ignore[arg-type]
    )
    if company_id:
        query = query.where(SyncRun.tally_company_id == company_id)
    return session.scalars(query.order_by(SyncRun.completed_at.desc()).limit(1)).first()


def outstanding(
    session: Session,
    page: PageParams,
    *,
    company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    overdue_only: bool = False,
    today: date | None = None,
) -> tuple[SyncRun | None, list[OutstandingOut], int, Decimal]:
    run = latest_outstanding_run(session, company_id)
    if run is None:
        return None, [], 0, Decimal(0)
    day = today or date.today()
    conditions: list[ColumnElement[bool]] = [OutstandingSnapshot.sync_run_id == run.id]
    if organisation_id:
        conditions.append(OutstandingSnapshot.organisation_id == organisation_id)
    if overdue_only:
        conditions.append(OutstandingSnapshot.due_date < day)
    total, pending = session.execute(
        select(func.count(), func.coalesce(func.sum(OutstandingSnapshot.pending_amount), 0)).where(
            *conditions
        )
    ).one()
    rows = session.scalars(
        select(OutstandingSnapshot)
        .where(*conditions)
        .order_by(
            OutstandingSnapshot.due_date.asc().nulls_last(),
            OutstandingSnapshot.party_ledger_name,
            OutstandingSnapshot.bill_reference,
        )
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    orgs = org_refs(session, [r.organisation_id for r in rows])
    items = [
        OutstandingOut(
            party_ledger_name=r.party_ledger_name,
            organisation=orgs.get(r.organisation_id) if r.organisation_id else None,
            bill_reference=r.bill_reference,
            bill_date=r.bill_date,
            due_date=r.due_date,
            days_overdue=(day - r.due_date).days if r.due_date and r.due_date < day else None,
            original_amount=money(r.original_amount) if r.original_amount is not None else None,
            pending_amount=money(r.pending_amount, r.currency_code),
        )
        for r in rows
    ]
    return run, items, int(total), Decimal(pending)


def as_of_date(session: Session, run_id: uuid.UUID) -> date | None:
    return session.scalar(
        select(func.max(OutstandingSnapshot.as_of_date)).where(
            OutstandingSnapshot.sync_run_id == run_id
        )
    )


# --- dispatch to invoice ----------------------------------------------------------------------
def dispatch_invoices(
    session: Session,
    page: PageParams,
    *,
    match: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> tuple[list[DispatchInvoiceRow], int, dict[str, int]]:
    """Match each dispatched consignment's invoice reference to a current Tally invoice.

    PROVISIONAL: matched on the invoice number as typed on the dispatch, case and spaces
    ignored, against current invoices of every active company. GBO has not yet said how its
    dispatch documents refer to Tally invoices (D13).
    """
    conditions: list[ColumnElement[bool]] = [Dispatch.status == "dispatched"]
    if from_date:
        conditions.append(Dispatch.dispatched_at >= _day_start(from_date))
    if to_date:
        conditions.append(Dispatch.dispatched_at < _day_start(to_date, 1))
    rows = session.execute(
        select(Dispatch, SalesOrder.order_number, SalesOrder.organisation_id)
        .join(SalesOrder, SalesOrder.id == Dispatch.sales_order_id)
        .where(*conditions)
        .order_by(Dispatch.dispatched_at.desc().nulls_last(), Dispatch.dispatch_number)
    ).all()
    refs = {_norm(d.invoice_reference) for d, _, _ in rows if d.invoice_reference}
    invoices: dict[str, list[InvoiceSnapshot]] = {}
    if refs:
        for inv in session.scalars(
            select(InvoiceSnapshot).where(
                InvoiceSnapshot.superseded_at.is_(None),
                func.upper(func.replace(InvoiceSnapshot.invoice_number, " ", "")).in_(refs),
            )
        ):
            invoices.setdefault(_norm(inv.invoice_number), []).append(inv)

    classified: list[tuple[Any, str, uuid.UUID, str, InvoiceSnapshot | None]] = []
    counts: dict[str, int] = {}
    for d, order_number, org_id in rows:
        found = invoices.get(_norm(d.invoice_reference)) if d.invoice_reference else None
        invoice = None
        if not d.invoice_reference:
            status = "no_invoice_reference"
        elif not found:
            status = "not_in_tally"
        else:
            live = [i for i in found if not i.is_cancelled]
            invoice = (live or found)[0]
            if not live:
                status = "cancelled_in_tally"
            elif invoice.organisation_id is not None and invoice.organisation_id != org_id:
                status = "customer_mismatch"
            else:
                status = "matched"
        counts[status] = counts.get(status, 0) + 1
        if match is None or match == status:
            classified.append((d, order_number, org_id, status, invoice))

    total = len(classified)
    window = classified[page.offset : page.offset + page.page_size]
    orgs = org_refs(session, [org for _, _, org, _, _ in window])
    out_invoices = {
        i.id: o
        for i, o in zip(
            [w[4] for w in window if w[4] is not None],
            invoices_out(session, [w[4] for w in window if w[4] is not None]),
            strict=True,
        )
    }
    items = [
        DispatchInvoiceRow(
            dispatch_id=d.id,
            dispatch_number=d.dispatch_number,
            dispatched_at=d.dispatched_at,
            order_number=order_number,
            customer=orgs[org_id],
            invoice_reference=d.invoice_reference,
            match=status,  # type: ignore[arg-type]
            invoice=out_invoices.get(invoice.id) if invoice else None,
        )
        for d, order_number, org_id, status, invoice in window
    ]
    return items, total, counts


def _norm(value: str | None) -> str:
    return (value or "").replace(" ", "").upper()


def _day_start(day: date, plus_days: int = 0) -> datetime:
    return datetime.combine(day + timedelta(days=plus_days), time.min, tzinfo=BUSINESS_TZ)
