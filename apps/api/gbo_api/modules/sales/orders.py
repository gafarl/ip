"""Sales orders: draft, confirmation (with approval when needed), hold, cancel, amend.

Flow (docs/decisions/0006-sales-provisional-rules.md):
draft -> confirm -> pending_approval (if needed) -> confirmed <-> on_hold; cancelled.
Every status change is written to sales.order_status_history.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales import pricing, scoping
from gbo_api.modules.sales.models import (
    ApprovalRequest,
    OrderItem,
    OrderStatusChange,
    Quotation,
    QuotationItem,
    SalesOrder,
)
from gbo_api.modules.sales.schemas import (
    ORDER_FIELDS_AFTER_CONFIRMATION,
    SalesOrderCreate,
    SalesOrderOut,
    SalesOrderPatch,
    StatusChangeOut,
)
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

READ = "sales.orders.read"
MANAGE = "sales.orders.manage"
AMEND = "sales.orders.amend"

CANCELLABLE = ("draft", "pending_approval", "confirmed", "on_hold")
_AUDITED = (
    "status",
    "requested_delivery_date",
    "billing_address_id",
    "delivery_address_id",
    "payment_terms",
    "freight_terms",
    "customer_po_number",
    "internal_notes",
    "subtotal",
    "tax_total",
    "grand_total",
)


def _snapshot(o: SalesOrder) -> dict[str, Any]:
    return {f: getattr(o, f) for f in _AUDITED}


def _load(session: Session, order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder:
    query = (
        select(SalesOrder).where(SalesOrder.id == order_id).options(selectinload(SalesOrder.items))
    )
    if lock:
        query = query.with_for_update(of=SalesOrder)
    order = session.scalars(query).first()
    if order is None:
        raise not_found("Sales order not found.")
    return order


def get_order(
    session: Session,
    principal: Principal,
    order_id: uuid.UUID,
    permission: str = READ,
    *,
    lock: bool = False,
) -> SalesOrder:
    order = _load(session, order_id, lock=lock)
    org = docs.load_organisation(session, order.organisation_id)
    scoping.require_document(session, principal, permission, org, order.created_by, "Sales order")
    return order


def list_orders(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    organisation_id: uuid.UUID | None,
    status: list[str] | None,
    q: str | None,
    from_date: Any,
    to_date: Any,
) -> tuple[list[SalesOrder], int]:
    query = select(SalesOrder).where(
        scoping.document_filter(
            session, principal, READ, SalesOrder.organisation_id, SalesOrder.created_by
        )
    )
    if organisation_id is not None:
        query = query.where(SalesOrder.organisation_id == organisation_id)
    if status:
        query = query.where(SalesOrder.status.in_(status))
    if from_date is not None:
        query = query.where(SalesOrder.order_date >= from_date)
    if to_date is not None:
        query = query.where(SalesOrder.order_date <= to_date)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                SalesOrder.order_number.ilike(like),
                SalesOrder.customer_po_number.ilike(like),
                SalesOrder.organisation_id.in_(
                    select(Organisation.id).where(Organisation.legal_name.ilike(like))
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(SalesOrder.items))
        .order_by(SalesOrder.created_at.desc(), SalesOrder.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def _require_status(o: SalesOrder, allowed: tuple[str, ...], action: str) -> None:
    if o.status not in allowed:
        raise conflict(
            f"A {o.status.replace('_', ' ')} order cannot be {action}.",
            "INVALID_STATUS",
            details={"status": o.status},
        )


def _require_no_dispatches(session: Session, o: SalesOrder, action: str) -> None:
    """Stock is reserved or issued against the order's lines once a dispatch exists (ADR 0007)."""
    from gbo_api.modules.logistics.models import Dispatch

    numbers = list(
        session.scalars(
            select(Dispatch.dispatch_number).where(
                Dispatch.sales_order_id == o.id, Dispatch.status != "cancelled"
            )
        )
    )
    if numbers:
        raise conflict(
            f"This order cannot be {action}: it has dispatches ({', '.join(numbers)}). "
            "Cancel any dispatch that has not left first.",
            "ORDER_HAS_DISPATCHES",
            details={"dispatches": numbers},
        )


def _history(
    session: Session, principal: Principal, o: SalesOrder, old: str | None, reason: str | None
) -> None:
    session.add(
        OrderStatusChange(
            sales_order_id=o.id,
            old_status=old,
            new_status=o.status,
            changed_by=principal.employee_id,
            reason=reason,
        )
    )


def set_status(
    session: Session,
    principal: Principal,
    o: SalesOrder,
    new_status: str,
    *,
    reason: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    old = o.status
    o.status = new_status
    session.flush()
    _history(session, principal, o, old, reason)
    audit.record(
        session,
        entity="sales.sales_orders",
        action="status_change",
        record_id=o.id,
        actor_employee_id=principal.employee_id,
        old={"status": old},
        new={"status": new_status, **(extra or {})},
        reason=reason,
    )


def _set_lines(session: Session, o: SalesOrder, lines: list[docs.LineValues]) -> None:
    if o.items:
        o.items.clear()
        session.flush()  # delete old lines before inserting new line numbers
    for line in lines:
        o.items.append(OrderItem(ordered_qty=line.quantity, **docs.line_fields(line)))
    docs.set_totals(o, lines)


def create_order(session: Session, principal: Principal, data: SalesOrderCreate) -> SalesOrder:
    org = docs.customer_for_document(session, principal, data.organisation_id, MANAGE)
    docs.check_address(session, org, data.billing_address_id, "billing_address_id")
    docs.check_address(session, org, data.delivery_address_id, "delivery_address_id")
    lines = docs.build_lines(session, org, data.currency, data.items)
    order = SalesOrder(
        order_number=next_document_number(session, "sales_order", "SO"),
        organisation_id=org.id,
        currency_code=data.currency,
        requested_delivery_date=data.requested_delivery_date,
        billing_address_id=data.billing_address_id,
        delivery_address_id=data.delivery_address_id,
        payment_terms=data.payment_terms,
        freight_terms=data.freight_terms,
        customer_po_number=data.customer_po_number,
        internal_notes=data.internal_notes,
        status="draft",
        created_by=principal.employee_id,
    )
    session.add(order)
    _set_lines(session, order, lines)
    session.flush()
    _history(session, principal, order, None, "Created")
    audit.record(
        session,
        entity="sales.sales_orders",
        action="insert",
        record_id=order.id,
        actor_employee_id=principal.employee_id,
        new={
            **_snapshot(order),
            "order_number": order.order_number,
            "organisation_id": org.id,
            "lines": docs.lines_snapshot(order.items, order.currency_code),
        },
    )
    return order


def update_order(
    session: Session,
    principal: Principal,
    order_id: uuid.UUID,
    data: SalesOrderPatch,
    if_match: str | None,
) -> SalesOrder:
    o = get_order(session, principal, order_id, MANAGE, lock=True)
    check_if_match(if_match, o.row_version)
    fields = data.model_fields_set
    if o.status in ("confirmed", "on_hold"):
        locked = sorted(fields - ORDER_FIELDS_AFTER_CONFIRMATION)
        if locked:
            raise conflict(
                "A confirmed order's prices, quantities and terms cannot be edited directly. "
                "Amend the order to change them.",
                "AMENDMENT_REQUIRED",
                details={"fields": locked},
            )
    else:
        _require_status(o, ("draft", "confirmed", "on_hold"), "edited")
    before = _snapshot(o)
    before_lines = docs.lines_snapshot(o.items, o.currency_code)
    org = docs.load_organisation(session, o.organisation_id)
    for name in ("billing_address_id", "delivery_address_id"):
        if name in fields:
            docs.check_address(session, org, getattr(data, name), name)
            setattr(o, name, getattr(data, name))
    for name in (
        "requested_delivery_date",
        "payment_terms",
        "freight_terms",
        "customer_po_number",
        "internal_notes",
    ):
        if name in fields:
            setattr(o, name, getattr(data, name))
    if data.items is not None:
        docs.customer_for_document(session, principal, org.id, MANAGE)
        _set_lines(session, o, docs.build_lines(session, org, o.currency_code, data.items))
    session.flush()
    old, new = audit.diff(before, _snapshot(o))
    after_lines = docs.lines_snapshot(o.items, o.currency_code)
    if after_lines != before_lines:
        old["lines"], new["lines"] = before_lines, after_lines
    if new:
        audit.record(
            session,
            entity="sales.sales_orders",
            action="update",
            record_id=o.id,
            actor_employee_id=principal.employee_id,
            old=old,
            new=new,
        )
    return o


def _quotation_terms(session: Session, o: SalesOrder) -> set[tuple[uuid.UUID, Decimal, Decimal]]:
    if o.quotation_id is None:
        return set()
    quotation = session.get(Quotation, o.quotation_id)
    if quotation is None or quotation.status != "converted":
        return set()
    items = session.scalars(select(QuotationItem).where(QuotationItem.quotation_id == quotation.id))
    return {(i.product_variant_id, i.unit_price, i.discount_percent) for i in items}


def approval_reasons(session: Session, o: SalesOrder) -> list[str]:
    """Lines carried unchanged from an accepted quotation were approved there."""
    policy = pricing.load_policy(session)
    approved_terms = _quotation_terms(session, o)
    pending = [
        line
        for line in o.items
        if (line.product_variant_id, line.unit_price, line.discount_percent) not in approved_terms
    ]
    return docs.document_reasons(policy, pending)


def document_snapshot(o: SalesOrder) -> dict[str, Any]:
    return {
        "order_number": o.order_number,
        "requested_delivery_date": o.requested_delivery_date.isoformat()
        if o.requested_delivery_date
        else None,
        "payment_terms": o.payment_terms,
        "lines": docs.lines_snapshot(o.items, o.currency_code),
        **docs.totals_snapshot(o, o.currency_code),
    }


def confirm_order(
    session: Session, principal: Principal, order_id: uuid.UUID, if_match: str | None
) -> SalesOrder:
    o = get_order(session, principal, order_id, MANAGE, lock=True)
    check_if_match(if_match, o.row_version)
    _require_status(o, ("draft",), "confirmed")
    docs.customer_for_document(session, principal, o.organisation_id, MANAGE)
    reasons = approval_reasons(session, o)
    if reasons:
        docs.open_approval(
            session,
            principal,
            reasons=reasons,
            snapshot=document_snapshot(o),
            sales_order_id=o.id,
        )
        set_status(
            session,
            principal,
            o,
            "pending_approval",
            reason="Waiting for price approval",
            extra={"reasons": reasons},
        )
    else:
        set_status(session, principal, o, "confirmed", reason="Confirmed")
    return o


def pending_request(session: Session, o: SalesOrder) -> ApprovalRequest | None:
    return session.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.sales_order_id == o.id, ApprovalRequest.status == "pending"
        )
    ).first()


def hold_order(
    session: Session, principal: Principal, order_id: uuid.UUID, reason: str, if_match: str | None
) -> SalesOrder:
    o = get_order(session, principal, order_id, MANAGE, lock=True)
    check_if_match(if_match, o.row_version)
    _require_status(o, ("confirmed", "partially_fulfilled"), "put on hold")
    set_status(session, principal, o, "on_hold", reason=reason)
    return o


def release_order(
    session: Session, principal: Principal, order_id: uuid.UUID, if_match: str | None
) -> SalesOrder:
    o = get_order(session, principal, order_id, MANAGE, lock=True)
    check_if_match(if_match, o.row_version)
    _require_status(o, ("on_hold",), "released")
    # Go back to the status the order had before the hold (confirmed or partly fulfilled).
    before = session.scalar(
        select(OrderStatusChange.old_status)
        .where(OrderStatusChange.sales_order_id == o.id, OrderStatusChange.new_status == "on_hold")
        .order_by(OrderStatusChange.changed_at.desc(), OrderStatusChange.id.desc())
        .limit(1)
    )
    restored = before if before in ("confirmed", "partially_fulfilled") else "confirmed"
    set_status(session, principal, o, restored, reason="Released from hold")
    return o


def cancel_order(
    session: Session, principal: Principal, order_id: uuid.UUID, reason: str, if_match: str | None
) -> SalesOrder:
    o = get_order(session, principal, order_id, MANAGE, lock=True)
    check_if_match(if_match, o.row_version)
    _require_status(o, CANCELLABLE, "cancelled")
    _require_no_dispatches(session, o, "cancelled")
    docs.cancel_pending(session, pending_request(session, o), "Order cancelled")
    set_status(session, principal, o, "cancelled", reason=reason)
    return o


def amend_order(
    session: Session, principal: Principal, order_id: uuid.UUID, reason: str, if_match: str | None
) -> SalesOrder:
    o = get_order(session, principal, order_id, AMEND, lock=True)
    check_if_match(if_match, o.row_version)
    _require_status(o, ("confirmed", "on_hold"), "amended")
    _require_no_dispatches(session, o, "amended")
    set_status(session, principal, o, "draft", reason=f"Amendment: {reason}")
    return o


def status_history(session: Session, o: SalesOrder) -> list[StatusChangeOut]:
    rows = list(
        session.scalars(
            select(OrderStatusChange)
            .where(OrderStatusChange.sales_order_id == o.id)
            .order_by(OrderStatusChange.changed_at, OrderStatusChange.id)
        )
    )
    people = docs.people_for(session, *(r.changed_by for r in rows))
    return [
        StatusChangeOut(
            old_status=r.old_status,
            new_status=r.new_status,
            changed_by=people.get(r.changed_by) if r.changed_by else None,
            changed_at=r.changed_at,
            reason=r.reason,
        )
        for r in rows
    ]


def orders_out(session: Session, rows: list[SalesOrder]) -> list[SalesOrderOut]:
    if not rows:
        return []
    policy = pricing.load_policy(session)
    orgs = {
        o.id: o
        for o in session.scalars(
            select(Organisation).where(Organisation.id.in_({r.organisation_id for r in rows}))
        )
    }
    quotation_ids = {r.quotation_id for r in rows if r.quotation_id}
    quotation_numbers: dict[uuid.UUID, str] = (
        dict(
            session.execute(
                select(Quotation.id, Quotation.quotation_number).where(
                    Quotation.id.in_(quotation_ids)
                )
            )
            .tuples()
            .all()
        )
        if quotation_ids
        else {}
    )
    requests: dict[uuid.UUID, ApprovalRequest] = {}
    for request in session.scalars(
        select(ApprovalRequest)
        .where(ApprovalRequest.sales_order_id.in_([r.id for r in rows]))
        .order_by(ApprovalRequest.requested_at)
    ):
        assert request.sales_order_id is not None
        requests[request.sales_order_id] = request
    people = docs.people_for(
        session,
        *(r.created_by for r in rows),
        *(a.requested_by for a in requests.values()),
        *(a.decided_by for a in requests.values()),
    )
    out: list[SalesOrderOut] = []
    for o in rows:
        reasons = approval_reasons(session, o) if o.status in ("draft", "pending_approval") else []
        out.append(
            SalesOrderOut(
                id=o.id,
                order_number=o.order_number,
                status=o.status,  # type: ignore[arg-type]
                organisation_id=o.organisation_id,
                organisation_name=orgs[o.organisation_id].legal_name,
                quotation_id=o.quotation_id,
                quotation_number=quotation_numbers.get(o.quotation_id) if o.quotation_id else None,
                currency=o.currency_code,
                order_date=o.order_date,
                requested_delivery_date=o.requested_delivery_date,
                billing_address_id=o.billing_address_id,
                delivery_address_id=o.delivery_address_id,
                payment_terms=o.payment_terms,
                freight_terms=o.freight_terms,
                customer_po_number=o.customer_po_number,
                internal_notes=o.internal_notes,
                items=docs.lines_out(policy, o.items, o.currency_code),
                subtotal=docs.money_out(o.subtotal, o.currency_code),
                tax_total=docs.money_out(o.tax_total, o.currency_code),
                total=docs.money_out(o.grand_total, o.currency_code),
                lines_without_tax_rate=sum(1 for line in o.items if line.tax_rate is None),
                needs_approval=bool(reasons),
                approval_reasons=reasons,
                approval=docs.approval_summary(requests.get(o.id), people),
                created_by=people.get(o.created_by) if o.created_by else None,
                created_at=o.created_at,
                updated_at=o.updated_at,
                version=o.row_version,
            )
        )
    return out


def one_out(session: Session, o: SalesOrder) -> SalesOrderOut:
    return orders_out(session, [o])[0]
