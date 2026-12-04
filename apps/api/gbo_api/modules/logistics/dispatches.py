"""Dispatches: reserve on creation, issue stock when dispatched (ADR 0007, D8 default).

planned -> picking -> packed -> ready -> dispatched (forward only, steps may be skipped);
cancelled from any state before dispatched. Every change is written to
logistics.dispatch_status_history and the audit log.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, false, func, or_, select, true
from sqlalchemy.orm import Session, selectinload

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.inventory.models import Batch, Facility, StockReservation
from gbo_api.modules.logistics.models import Dispatch, DispatchItem, DispatchStatusChange
from gbo_api.modules.logistics.schemas import (
    DispatchCreate,
    DispatchLineOut,
    DispatchOut,
    DispatchPatch,
    DispatchStatusChangeOut,
    Fulfilment,
    FulfilmentLine,
)
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales import orders as order_svc
from gbo_api.modules.sales import scoping as sales_scoping
from gbo_api.modules.sales.models import OrderItem, ProductVariant, SalesOrder
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, not_found
from gbo_api.shared.numbering import BUSINESS_TZ, next_document_number
from gbo_api.shared.pagination import PageParams

READ = "logistics.dispatches.read"
MANAGE = "logistics.dispatches.manage"

STEPS = ("planned", "picking", "packed", "ready", "dispatched")
OPEN = ("planned", "picking", "packed", "ready")
DISPATCHABLE_ORDER = ("confirmed", "partially_fulfilled")
ZERO = Decimal(0)


# --- scope -----------------------------------------------------------------------------------
def dispatch_filter(session: Session, principal: Principal, permission: str) -> ColumnElement[bool]:
    """Facility grants reach that facility's dispatches; other grants follow the order."""
    scope = principal.scope_for(permission)
    if scope.company:
        return true()
    clauses: list[ColumnElement[bool]] = []
    if scope.facility_ids:
        clauses.append(Dispatch.facility_id.in_(scope.facility_ids))
    if scope.territory_ids or scope.department_ids or scope.assigned_only_for:
        clauses.append(
            Dispatch.sales_order_id.in_(
                select(SalesOrder.id).where(
                    sales_scoping.document_filter(
                        session,
                        principal,
                        permission,
                        SalesOrder.organisation_id,
                        SalesOrder.created_by,
                    )
                )
            )
        )
    if scope.assigned_only_for:
        clauses.append(Dispatch.created_by == scope.assigned_only_for)
    return or_(*clauses) if clauses else false()


def get_dispatch(
    session: Session,
    principal: Principal,
    dispatch_id: uuid.UUID,
    permission: str = READ,
    *,
    lock: bool = False,
) -> Dispatch:
    query = (
        select(Dispatch)
        .where(Dispatch.id == dispatch_id, dispatch_filter(session, principal, permission))
        .options(selectinload(Dispatch.items))
    )
    if lock:
        query = query.with_for_update(of=Dispatch)
    dispatch = session.scalars(query).first()
    if dispatch is None:
        raise not_found("Dispatch not found.")
    return dispatch


# --- quantities ------------------------------------------------------------------------------
def committed(
    session: Session, item_ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[Decimal, Decimal]]:
    """Per order line: (quantity in open dispatches, quantity dispatched)."""
    totals: dict[uuid.UUID, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
    if not item_ids:
        return {}
    rows = session.execute(
        select(DispatchItem.order_item_id, Dispatch.status, func.sum(DispatchItem.quantity_packed))
        .join(Dispatch, Dispatch.id == DispatchItem.dispatch_id)
        .where(DispatchItem.order_item_id.in_(item_ids), Dispatch.status != "cancelled")
        .group_by(DispatchItem.order_item_id, Dispatch.status)
    )
    for item_id, status, amount in rows:
        totals[item_id][1 if status == "dispatched" else 0] += Decimal(amount)
    return {k: (v[0], v[1]) for k, v in totals.items()}


def fulfilment(session: Session, order: SalesOrder) -> Fulfilment:
    org = docs.load_organisation(session, order.organisation_id)
    counts = committed(session, {i.id for i in order.items})
    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(
                ProductVariant.id.in_({i.product_variant_id for i in order.items})
            )
        )
    }
    lines = []
    for item in order.items:
        variant = variants[item.product_variant_id]
        unit = item.unit or variant.sales_unit
        planned, done = counts.get(item.id, (ZERO, ZERO))
        remaining = max(item.ordered_qty - planned - done, ZERO)
        lines.append(
            FulfilmentLine(
                order_item_id=item.id,
                line_no=item.line_no,
                product_id=variant.product_id,
                variant_id=variant.id,
                sku=variant.sku,
                description=item.description,
                batch_tracked=variant.product.is_batch_tracked,
                ordered=stock.qty(item.ordered_qty, unit),
                in_open_dispatches=stock.qty(planned, unit),
                dispatched=stock.qty(done, unit),
                remaining=stock.qty(remaining, unit),
            )
        )
    return Fulfilment(
        order_id=order.id,
        order_number=order.order_number,
        organisation_id=org.id,
        organisation_name=org.legal_name,
        status=order.status,
        dispatchable=order.status in DISPATCHABLE_ORDER,
        lines=lines,
    )


def dispatch_queue(
    session: Session, page: PageParams, q: str | None
) -> tuple[list[SalesOrder], int]:
    query = select(SalesOrder).where(SalesOrder.status.in_((*DISPATCHABLE_ORDER, "on_hold")))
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
        .order_by(SalesOrder.requested_delivery_date.asc().nulls_last(), SalesOrder.order_date)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


# --- helpers ---------------------------------------------------------------------------------
def _as_datetime(day: date) -> datetime:
    return datetime.combine(day, time(12), BUSINESS_TZ)


def _history(
    session: Session, principal: Principal, d: Dispatch, old: str | None, reason: str | None
) -> None:
    session.add(
        DispatchStatusChange(
            dispatch_id=d.id,
            old_status=old,
            new_status=d.status,
            changed_by=principal.employee_id,
            reason=reason,
        )
    )


def _status_change(
    session: Session,
    principal: Principal,
    d: Dispatch,
    new_status: str,
    reason: str | None,
    extra: dict[str, Any] | None = None,
) -> None:
    old = d.status
    d.status = new_status
    session.flush()
    _history(session, principal, d, old, reason)
    audit.record(
        session,
        entity="logistics.dispatches",
        action="status_change",
        record_id=d.id,
        actor_employee_id=principal.employee_id,
        old={"status": old},
        new={"status": new_status, **(extra or {})},
        reason=reason,
    )


def _order_not_dispatchable(order: SalesOrder) -> Exception:
    return conflict(
        f"Order {order.order_number} is {order.status.replace('_', ' ')}; "
        "only confirmed or partly fulfilled orders can be dispatched.",
        "ORDER_NOT_DISPATCHABLE",
        details={"status": order.status},
    )


def _batch_not_usable(problem: str) -> Exception:
    return conflict(problem, "BATCH_NOT_USABLE")


# --- create ----------------------------------------------------------------------------------
def create_dispatch(session: Session, principal: Principal, data: DispatchCreate) -> Dispatch:
    order = session.scalars(
        select(SalesOrder)
        .where(SalesOrder.id == data.order_id)
        .options(selectinload(SalesOrder.items))
        .with_for_update(of=SalesOrder)
    ).first()
    if order is None:
        raise stock.validation_error("Sales order not found.", "order_id")
    if order.status not in DISPATCHABLE_ORDER:
        raise _order_not_dispatchable(order)
    facility = stock.require_facility(session, principal, MANAGE, data.facility_id)
    day = data.dispatch_date or docs.today()
    items = {i.id: i for i in order.items}

    prepared: list[tuple[OrderItem, ProductVariant, Batch | None, Decimal]] = []
    for idx, line in enumerate(data.items):
        item = items.get(line.order_item_id)
        if item is None:
            raise stock.validation_error(
                "This line is not on the order.", f"items[{idx}].order_item_id"
            )
        variant = stock.load_variant(session, item.product_variant_id)
        if line.quantity.unit is not None and line.quantity.unit != variant.sales_unit:
            raise stock.validation_error(
                f"{variant.sku} is counted in {variant.sales_unit}.", f"items[{idx}].quantity.unit"
            )
        batch = stock.resolve_batch(
            session, variant.product, line.batch_id, f"items[{idx}].batch_id"
        )
        if batch is not None and (problem := stock.batch_problem(batch, day)):
            raise _batch_not_usable(problem)
        prepared.append((item, variant, batch, line.quantity.value))

    # Order lines: never more than is still open.
    counts = committed(session, set(items))
    per_item: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for item, _, _, amount in prepared:
        per_item[item.id] += amount
    for item_id, amount in per_item.items():
        item = items[item_id]
        planned, done = counts.get(item_id, (ZERO, ZERO))
        remaining = item.ordered_qty - planned - done
        if amount > remaining:
            raise conflict(
                f"Line {item.line_no}: only {max(remaining, ZERO).normalize():f} left to dispatch, "
                f"{amount.normalize():f} requested.",
                "EXCEEDS_ORDER_QUANTITY",
                details={"order_item_id": str(item_id), "remaining": f"{max(remaining, ZERO):f}"},
            )

    # Stock: lock, then check availability per variant and batch.
    stock.lock_many(session, {(facility.id, v.id) for _, v, _, _ in prepared})
    per_stock: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = defaultdict(lambda: ZERO)
    for _, variant, batch, amount in prepared:
        per_stock[(variant.id, batch.id if batch else None)] += amount
    for (variant_id, batch_id), amount in per_stock.items():
        have = stock.free(session, facility.id, variant_id, batch_id)
        if have < amount:
            v = stock.load_variant(session, variant_id)
            b = session.get(Batch, batch_id) if batch_id else None
            raise stock.insufficient(amount, have, v.sales_unit, v.sku, b)

    dispatch = Dispatch(
        dispatch_number=next_document_number(session, "dispatch", "DS"),
        sales_order_id=order.id,
        facility_id=facility.id,
        dispatch_date=_as_datetime(day) if data.dispatch_date else None,
        status="planned",
        invoice_reference=data.invoice_reference,
        eway_bill_number=data.eway_bill_number,
        notes=data.notes,
        created_by=principal.employee_id,
    )
    session.add(dispatch)
    for n, (item, variant, batch, amount) in enumerate(prepared, start=1):
        dispatch.items.append(
            DispatchItem(
                line_no=n,
                order_item_id=item.id,
                product_variant_id=variant.id,
                batch_id=batch.id if batch else None,
                quantity_packed=amount,
                unit=variant.sales_unit,
            )
        )
    session.flush()
    for di in dispatch.items:
        session.add(
            StockReservation(
                order_item_id=di.order_item_id,
                facility_id=facility.id,
                product_variant_id=di.product_variant_id,
                batch_id=di.batch_id,
                dispatch_item_id=di.id,
                reserved_qty=di.quantity_packed,
                status="active",
                created_by=principal.employee_id,
            )
        )
    _history(session, principal, dispatch, None, f"Created for order {order.order_number}")
    session.flush()
    audit.record(
        session,
        entity="logistics.dispatches",
        action="insert",
        record_id=dispatch.id,
        actor_employee_id=principal.employee_id,
        new={
            "dispatch_number": dispatch.dispatch_number,
            "sales_order_id": order.id,
            "facility_id": facility.id,
            "lines": [
                {
                    "order_item_id": str(i.order_item_id),
                    "batch_id": str(i.batch_id) if i.batch_id else None,
                    "quantity": f"{i.quantity_packed:f}",
                }
                for i in dispatch.items
            ],
        },
    )
    return dispatch


# --- changes ---------------------------------------------------------------------------------
_EDITABLE_AFTER_DISPATCH = {"invoice_reference", "eway_bill_number", "notes"}


def update_dispatch(
    session: Session,
    principal: Principal,
    dispatch_id: uuid.UUID,
    data: DispatchPatch,
    if_match: str | None,
) -> Dispatch:
    d = get_dispatch(session, principal, dispatch_id, MANAGE, lock=True)
    check_if_match(if_match, d.row_version)
    fields = data.model_fields_set
    if d.status == "cancelled":
        raise conflict("A cancelled dispatch cannot be changed.", "INVALID_STATUS")
    if d.status == "dispatched" and fields - _EDITABLE_AFTER_DISPATCH:
        raise conflict(
            "After dispatch only the invoice reference, e-way bill and notes can change.",
            "INVALID_STATUS",
        )
    old = {f: getattr(d, f) for f in ("dispatch_date", *_EDITABLE_AFTER_DISPATCH)}
    if "dispatch_date" in fields:
        d.dispatch_date = _as_datetime(data.dispatch_date) if data.dispatch_date else None
    for f in _EDITABLE_AFTER_DISPATCH & fields:
        setattr(d, f, getattr(data, f))
    session.flush()
    audit.record(
        session,
        entity="logistics.dispatches",
        action="update",
        record_id=d.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new={f: getattr(d, f) for f in old},
    )
    return d


def _reservations(session: Session, d: Dispatch) -> list[StockReservation]:
    return list(
        session.scalars(
            select(StockReservation)
            .where(
                StockReservation.dispatch_item_id.in_([i.id for i in d.items]),
                StockReservation.status == "active",
            )
            .with_for_update()
        )
    )


def advance(
    session: Session,
    principal: Principal,
    dispatch_id: uuid.UUID,
    step: str,
    if_match: str | None,
) -> Dispatch:
    d = get_dispatch(session, principal, dispatch_id, MANAGE, lock=True)
    check_if_match(if_match, d.row_version)
    if d.status not in OPEN:
        raise conflict(f"This dispatch is already {d.status}.", "INVALID_STATUS")
    if STEPS.index(step) <= STEPS.index(d.status):
        raise conflict(
            f"A dispatch moves forward only; it is already {d.status}.", "INVALID_STATUS"
        )
    if step == "dispatched":
        _issue(session, principal, d)
    else:
        _status_change(session, principal, d, step, None)
    return d


def _issue(session: Session, principal: Principal, d: Dispatch) -> None:
    order = session.scalars(
        select(SalesOrder)
        .where(SalesOrder.id == d.sales_order_id)
        .options(selectinload(SalesOrder.items))
        .with_for_update(of=SalesOrder)
    ).one()
    if order.status not in DISPATCHABLE_ORDER:
        raise _order_not_dispatchable(order)
    held = _reservations(session, d)
    own = {r.id for r in held}
    stock.lock_many(session, {(d.facility_id, i.product_variant_id) for i in d.items})
    day = d.dispatch_date.astimezone(BUSINESS_TZ).date() if d.dispatch_date else docs.today()
    needed: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = defaultdict(lambda: ZERO)
    for item in d.items:
        if item.batch_id is not None:
            batch = session.get(Batch, item.batch_id)
            assert batch is not None
            if problem := stock.batch_problem(batch, day):
                raise _batch_not_usable(problem)
        needed[(item.product_variant_id, item.batch_id)] += item.quantity_packed
    for (variant_id, batch_id), amount in needed.items():
        have = stock.on_hand(session, d.facility_id, variant_id, batch_id) - stock.reserved(
            session, d.facility_id, variant_id, batch_id, excluding=own
        )
        if have < amount:
            variant = session.get(ProductVariant, variant_id)
            assert variant is not None
            batch = session.get(Batch, batch_id) if batch_id else None
            raise stock.insufficient(amount, have, variant.sales_unit, variant.sku, batch)
    now = datetime.now(UTC)
    for item in d.items:
        variant = session.get(ProductVariant, item.product_variant_id)
        assert variant is not None
        stock.post(
            session,
            principal,
            facility_id=d.facility_id,
            variant=variant,
            batch_id=item.batch_id,
            movement_type="issue",
            direction="out",
            quantity=item.quantity_packed,
            reference_type="dispatch",
            reference_id=d.id,
            notes=f"Dispatch {d.dispatch_number}",
        )
    for r in held:
        r.status = "consumed"
        r.closed_at = now
        r.close_reason = f"Dispatched on {d.dispatch_number}"
    d.dispatched_at = now
    d.dispatched_by = principal.employee_id
    if d.dispatch_date is None:
        d.dispatch_date = now
    _status_change(session, principal, d, "dispatched", None)

    counts = committed(session, {i.id for i in order.items})
    complete = all(counts.get(i.id, (ZERO, ZERO))[1] >= i.ordered_qty for i in order.items)
    new_status = "fulfilled" if complete else "partially_fulfilled"
    if order.status != new_status:
        order_svc.set_status(
            session,
            principal,
            order,
            new_status,
            reason=f"Dispatch {d.dispatch_number} dispatched",
        )


def cancel_dispatch(
    session: Session,
    principal: Principal,
    dispatch_id: uuid.UUID,
    reason: str,
    if_match: str | None,
) -> Dispatch:
    d = get_dispatch(session, principal, dispatch_id, MANAGE, lock=True)
    check_if_match(if_match, d.row_version)
    if d.status not in OPEN:
        raise conflict(f"A {d.status} dispatch cannot be cancelled.", "INVALID_STATUS")
    now = datetime.now(UTC)
    for r in _reservations(session, d):
        r.status = "cancelled"
        r.closed_at = now
        r.close_reason = f"Dispatch cancelled: {reason}"
    d.cancelled_at = now
    d.cancel_reason = reason
    _status_change(session, principal, d, "cancelled", reason)
    return d


# --- reads -----------------------------------------------------------------------------------
def list_dispatches(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    order_id: uuid.UUID | None,
    facility_id: uuid.UUID | None,
    status: list[str] | None,
    from_date: date | None,
    to_date: date | None,
    q: str | None,
) -> tuple[list[Dispatch], int]:
    query = select(Dispatch).where(dispatch_filter(session, principal, READ))
    if order_id is not None:
        query = query.where(Dispatch.sales_order_id == order_id)
    if facility_id is not None:
        query = query.where(Dispatch.facility_id == facility_id)
    if status:
        query = query.where(Dispatch.status.in_(status))
    day = func.date(
        func.timezone("Asia/Kolkata", func.coalesce(Dispatch.dispatch_date, Dispatch.created_at))
    )
    if from_date is not None:
        query = query.where(day >= from_date)
    if to_date is not None:
        query = query.where(day <= to_date)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                Dispatch.dispatch_number.ilike(like),
                Dispatch.invoice_reference.ilike(like),
                Dispatch.sales_order_id.in_(
                    select(SalesOrder.id).where(
                        or_(
                            SalesOrder.order_number.ilike(like),
                            SalesOrder.organisation_id.in_(
                                select(Organisation.id).where(Organisation.legal_name.ilike(like))
                            ),
                        )
                    )
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(Dispatch.items))
        .order_by(Dispatch.created_at.desc(), Dispatch.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def dispatches_out(session: Session, rows: list[Dispatch]) -> list[DispatchOut]:
    if not rows:
        return []
    orders = {
        o.id: o
        for o in session.scalars(
            select(SalesOrder).where(SalesOrder.id.in_({d.sales_order_id for d in rows}))
        )
    }
    orgs = {
        o.id: o
        for o in session.scalars(
            select(Organisation).where(
                Organisation.id.in_({o.organisation_id for o in orders.values()})
            )
        )
    }
    facilities = {
        f.id: f
        for f in session.scalars(
            select(Facility).where(Facility.id.in_({d.facility_id for d in rows}))
        )
    }
    lines = [i for d in rows for i in d.items]
    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(
                ProductVariant.id.in_({i.product_variant_id for i in lines})
            )
        )
    }
    batches = {
        b.id: b
        for b in session.scalars(
            select(Batch).where(Batch.id.in_({i.batch_id for i in lines if i.batch_id}))
        )
    }
    order_items = {
        i.id: i
        for i in session.scalars(
            select(OrderItem).where(OrderItem.id.in_({i.order_item_id for i in lines}))
        )
    }
    reservation_status: dict[uuid.UUID, str] = {}
    for item_id, status in session.execute(
        select(StockReservation.dispatch_item_id, StockReservation.status)
        .where(StockReservation.dispatch_item_id.in_({i.id for i in lines}))
        .order_by(StockReservation.created_at)
    ):
        reservation_status[item_id] = status
    people = docs.people_for(
        session, *(d.created_by for d in rows), *(d.dispatched_by for d in rows)
    )
    from gbo_api.modules.logistics.shipments import for_dispatches

    shipments = for_dispatches(session, {d.id for d in rows})
    out = []
    for d in rows:
        order = orders[d.sales_order_id]
        out.append(
            DispatchOut(
                id=d.id,
                dispatch_number=d.dispatch_number,
                order_id=order.id,
                order_number=order.order_number,
                organisation_id=order.organisation_id,
                organisation_name=orgs[order.organisation_id].legal_name,
                facility_id=d.facility_id,
                facility_name=facilities[d.facility_id].facility_name,
                dispatch_date=d.dispatch_date.astimezone(BUSINESS_TZ).date()
                if d.dispatch_date
                else None,
                status=d.status,  # type: ignore[arg-type]
                invoice_reference=d.invoice_reference,
                eway_bill_number=d.eway_bill_number,
                notes=d.notes,
                items=[
                    DispatchLineOut(
                        id=i.id,
                        line_no=i.line_no,
                        order_item_id=i.order_item_id,
                        product_id=variants[i.product_variant_id].product_id,
                        variant_id=i.product_variant_id,
                        sku=variants[i.product_variant_id].sku,
                        description=order_items[i.order_item_id].description,
                        batch_id=i.batch_id,
                        batch_number=batches[i.batch_id].batch_number if i.batch_id else None,
                        quantity=stock.qty(
                            i.quantity_packed, i.unit or variants[i.product_variant_id].sales_unit
                        ),
                        reservation_status=reservation_status.get(i.id),
                    )
                    for i in d.items
                ],
                dispatched_at=d.dispatched_at,
                dispatched_by=people.get(d.dispatched_by) if d.dispatched_by else None,
                cancelled_at=d.cancelled_at,
                cancel_reason=d.cancel_reason,
                shipment_id=shipments[d.id].id if d.id in shipments else None,
                shipment_number=shipments[d.id].shipment_number if d.id in shipments else None,
                shipment_status=shipments[d.id].status if d.id in shipments else None,
                created_by=people.get(d.created_by) if d.created_by else None,
                created_at=d.created_at,
                updated_at=d.updated_at,
                version=d.row_version,
            )
        )
    return out


def status_history(session: Session, d: Dispatch) -> list[DispatchStatusChangeOut]:
    rows = list(
        session.scalars(
            select(DispatchStatusChange)
            .where(DispatchStatusChange.dispatch_id == d.id)
            .order_by(DispatchStatusChange.changed_at, DispatchStatusChange.id)
        )
    )
    people = docs.people_for(session, *(r.changed_by for r in rows))
    return [
        DispatchStatusChangeOut(
            old_status=r.old_status,
            new_status=r.new_status,
            changed_by=people.get(r.changed_by) if r.changed_by else None,
            changed_at=r.changed_at,
            reason=r.reason,
        )
        for r in rows
    ]
