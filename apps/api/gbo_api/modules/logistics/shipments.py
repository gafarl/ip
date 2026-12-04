"""Shipments, manual tracking and logistics issues (phase 4b, ADR 0008).

D9 default: one shipment per dispatch, registered once the dispatch is dispatched (its stock
is already issued). Lines are copied from the dispatch, so a shipment always matches what
left the warehouse.

Three separate statuses replace the spec's single 15-value enum (spec review 4.6 #23):
  status               transport: dispatched, in_transit, delayed, exception,
                       out_for_delivery, delivered, returned (or cancelled)
  confirmation_status  not_requested, requested, confirmed, discrepancy, not_received
  pod_status           missing, pending, verified, rejected
plus open claims. A shipment is closed (closed_at) once delivered or returned, POD
verified (unless returned) and no claim is open.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.inventory.models import Batch, Facility
from gbo_api.modules.logistics import dispatches
from gbo_api.modules.logistics.delivery_schemas import (
    IssueStatus,
    LinkState,
    LogisticsIssueCreate,
    LogisticsIssueOut,
    LogisticsIssuePatch,
    ShipmentCreate,
    ShipmentLineOut,
    ShipmentOut,
    ShipmentPatch,
    TrackingEventCreate,
    TrackingEventOut,
)
from gbo_api.modules.logistics.models import (
    ConfirmationToken,
    DeliveryClaim,
    DeliveryConfirmation,
    Dispatch,
    LogisticsIssue,
    PodDocument,
    Shipment,
    ShipmentItem,
    TrackingEvent,
)
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import OrderItem, ProductVariant, SalesOrder
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import ApiError, conflict, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

READ = "logistics.shipments.read"
MANAGE = "logistics.shipments.manage"

EVENT_STATUS = {
    "picked_up": "in_transit",
    "in_transit": "in_transit",
    "reached_hub": "in_transit",
    "delayed": "delayed",
    "exception": "exception",
    "out_for_delivery": "out_for_delivery",
    "delivered": "delivered",
    "returned": "returned",
}
ARRIVED = ("delivered", "returned")
OPEN_CLAIM = ("open", "under_review", "approved", "rejected", "settled")
FUTURE_SLACK = timedelta(minutes=10)


def validation_error(message: str, field: str) -> ApiError:
    return docs.validation_error(message, field)


# --- scope and loading ------------------------------------------------------------------------
def shipment_filter(session: Session, principal: Principal, permission: str) -> ColumnElement[bool]:
    """Same reach as the dispatch: its facility, or the order's customer."""
    return Shipment.dispatch_id.in_(
        select(Dispatch.id).where(dispatches.dispatch_filter(session, principal, permission))
    )


def get_shipment(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    permission: str = READ,
    *,
    lock: bool = False,
) -> Shipment:
    query = (
        select(Shipment)
        .where(Shipment.id == shipment_id, shipment_filter(session, principal, permission))
        .options(selectinload(Shipment.items))
    )
    if lock:
        query = query.with_for_update(of=Shipment)
    shipment = session.scalars(query).first()
    if shipment is None:
        raise not_found("Shipment not found.")
    return shipment


def require_active(s: Shipment, action: str) -> None:
    if s.cancelled_at is not None:
        raise conflict(f"A cancelled shipment cannot {action}.", "SHIPMENT_CANCELLED")
    if s.closed_at is not None:
        raise conflict(f"A closed shipment cannot {action}.", "SHIPMENT_CLOSED")


def audit_change(
    session: Session,
    principal: Principal | None,
    s: Shipment,
    action: str,
    new: dict[str, Any],
    old: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    session.flush()
    audit.record(
        session,
        entity="logistics.shipments",
        action=action,  # type: ignore[arg-type]
        record_id=s.id,
        actor_employee_id=principal.employee_id if principal else None,
        actor_type="user" if principal else "system",
        old=old,
        new=new,
        reason=reason,
    )


# --- create and edit --------------------------------------------------------------------------
def create_shipment(
    session: Session, principal: Principal, dispatch_id: uuid.UUID, data: ShipmentCreate
) -> Shipment:
    d = dispatches.get_dispatch(session, principal, dispatch_id, MANAGE, lock=True)
    if d.status != "dispatched":
        raise conflict(
            "Register the shipment once the dispatch is marked dispatched.",
            "DISPATCH_NOT_DISPATCHED",
        )
    existing = session.scalars(
        select(Shipment).where(Shipment.dispatch_id == d.id, Shipment.status != "cancelled")
    ).first()
    if existing is not None:
        raise conflict(
            f"Dispatch {d.dispatch_number} already has shipment {existing.shipment_number}.",
            "SHIPMENT_EXISTS",
            details={"shipment_id": str(existing.id)},
        )
    if data.tracking_mode != "manual":
        raise validation_error("Only manual tracking is available for now.", "tracking_mode")
    if data.transporter_id is not None:
        raise validation_error(
            "The transporter list is not set up yet; give the transporter's name.",
            "transporter_id",
        )
    left = data.dispatched_at or d.dispatched_at
    if left and left > datetime.now(UTC) + FUTURE_SLACK:
        raise validation_error("The dispatch time cannot be in the future.", "dispatched_at")
    if data.expected_delivery_at and left and data.expected_delivery_at < left:
        raise validation_error(
            "Expected delivery cannot be before dispatch.", "expected_delivery_at"
        )
    order = session.get(SalesOrder, d.sales_order_id)
    assert order is not None
    s = Shipment(
        shipment_number=next_document_number(session, "shipment", "SH"),
        dispatch_id=d.id,
        destination_address_id=order.delivery_address_id,
        transport_mode=data.transport_mode,
        transporter_name=data.transporter_name,
        vehicle_number=data.vehicle_number,
        driver_phone=data.driver_phone,
        lr_gr_number=data.lr_number,
        tracking_reference=data.tracking_reference,
        tracking_method="manual",
        notes=data.notes,
        dispatch_at=left,
        estimated_delivery_at=data.expected_delivery_at,
        status="dispatched",
        created_by=principal.employee_id,
    )
    for item in d.items:
        s.items.append(
            ShipmentItem(
                line_no=item.line_no,
                dispatch_item_id=item.id,
                product_variant_id=item.product_variant_id,
                batch_id=item.batch_id,
                quantity_dispatched=item.quantity_packed,
                unit=item.unit,
            )
        )
    session.add(s)
    audit_change(
        session,
        principal,
        s,
        "insert",
        {
            "shipment_number": s.shipment_number,
            "dispatch_id": d.id,
            "transporter_name": s.transporter_name,
            "vehicle_number": s.vehicle_number,
            "lr_number": s.lr_gr_number,
        },
    )
    return s


_PATCH_FIELDS = {
    "transporter_name": "transporter_name",
    "vehicle_number": "vehicle_number",
    "driver_phone": "driver_phone",
    "lr_number": "lr_gr_number",
    "tracking_reference": "tracking_reference",
    "expected_delivery_at": "estimated_delivery_at",
    "notes": "notes",
}


def update_shipment(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    data: ShipmentPatch,
    if_match: str | None,
) -> Shipment:
    s = get_shipment(session, principal, shipment_id, MANAGE, lock=True)
    check_if_match(if_match, s.row_version)
    require_active(s, "be changed")
    fields = data.model_fields_set & set(_PATCH_FIELDS)
    if (
        "expected_delivery_at" in fields
        and data.expected_delivery_at
        and s.dispatch_at
        and data.expected_delivery_at < s.dispatch_at
    ):
        raise validation_error(
            "Expected delivery cannot be before dispatch.", "expected_delivery_at"
        )
    old = {f: getattr(s, col) for f, col in _PATCH_FIELDS.items() if f in fields}
    for f in fields:
        setattr(s, _PATCH_FIELDS[f], getattr(data, f))
    audit_change(
        session,
        principal,
        s,
        "update",
        {f: getattr(s, _PATCH_FIELDS[f]) for f in fields},
        old,
    )
    return s


# --- tracking ---------------------------------------------------------------------------------
def recompute_transport(session: Session, s: Shipment) -> None:
    """Transport status follows the latest event by event time (back-dated entries fit in)."""
    latest = session.scalars(
        select(TrackingEvent)
        .where(TrackingEvent.shipment_id == s.id, TrackingEvent.event_type != "booked")
        .order_by(TrackingEvent.event_at.desc(), TrackingEvent.recorded_at.desc())
        .limit(1)
    ).first()
    s.status = EVENT_STATUS[latest.event_type] if latest else "dispatched"
    if s.status == "delivered":
        delivered = session.scalar(
            select(func.min(TrackingEvent.event_at)).where(
                TrackingEvent.shipment_id == s.id, TrackingEvent.event_type == "delivered"
            )
        )
        s.delivered_at = delivered
    elif s.status != "returned":
        s.delivered_at = None


def add_tracking_event(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    data: TrackingEventCreate,
) -> tuple[Shipment, TrackingEvent]:
    s = get_shipment(session, principal, shipment_id, MANAGE, lock=True)
    require_active(s, "take tracking updates")
    if data.source != "manual":
        raise validation_error("Only manual tracking is available for now.", "source")
    if data.attachment_id is not None:
        raise validation_error("Attach photos as proof of delivery instead.", "attachment_id")
    now = datetime.now(UTC)
    if data.event_time > now + FUTURE_SLACK:
        raise validation_error("The event time cannot be in the future.", "event_time")
    if s.dispatch_at and data.event_time < s.dispatch_at - timedelta(days=1):
        raise validation_error("The event time is before the shipment left.", "event_time")
    event = TrackingEvent(
        shipment_id=s.id,
        event_type=data.event_type,
        event_at=data.event_time,
        location_text=data.location_text,
        notes=data.notes,
        source="manual",
        reported_by=principal.employee_id,
    )
    session.add(event)
    session.flush()
    old = s.status
    recompute_transport(session, s)
    audit_change(
        session,
        principal,
        s,
        "status_change" if s.status != old else "update",
        {"tracking_event": data.event_type, "event_time": data.event_time, "status": s.status},
        {"status": old},
    )
    return s, event


def customer_delivered(session: Session, s: Shipment, when: datetime) -> None:
    """A customer's 'received' confirmation is delivery evidence: add it to the timeline."""
    if s.status in ARRIVED:
        return
    session.add(
        TrackingEvent(
            shipment_id=s.id,
            event_type="delivered",
            event_at=when,
            source="customer",
            notes="Customer confirmed receipt",
        )
    )
    session.flush()
    recompute_transport(session, s)


# --- cancel and close -------------------------------------------------------------------------
def revoke_live_tokens(session: Session, shipment_id: uuid.UUID, reason: str) -> int:
    tokens = session.scalars(
        select(ConfirmationToken)
        .where(
            ConfirmationToken.shipment_id == shipment_id,
            ConfirmationToken.used_at.is_(None),
            ConfirmationToken.revoked_at.is_(None),
        )
        .with_for_update()
    ).all()
    now = datetime.now(UTC)
    for t in tokens:
        t.revoked_at = now
        t.revoke_reason = reason
    session.flush()
    return len(tokens)


def cancel_shipment(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    reason: str,
    if_match: str | None,
) -> Shipment:
    s = get_shipment(session, principal, shipment_id, MANAGE, lock=True)
    check_if_match(if_match, s.row_version)
    require_active(s, "be cancelled")
    moved = session.scalar(
        select(func.count())
        .select_from(TrackingEvent)
        .where(TrackingEvent.shipment_id == s.id, TrackingEvent.event_type != "booked")
    )
    has_records = any(
        session.scalar(select(func.count()).select_from(model).where(model.shipment_id == s.id))
        for model in (DeliveryConfirmation, PodDocument, DeliveryClaim)
    )
    if moved or has_records:
        raise conflict(
            "Only a shipment entered by mistake can be cancelled: this one already has "
            "tracking, a confirmation, POD or a claim.",
            "SHIPMENT_IN_USE",
        )
    revoke_live_tokens(session, s.id, "Shipment cancelled")
    s.status = "cancelled"
    s.cancelled_at = datetime.now(UTC)
    s.cancel_reason = reason
    audit_change(session, principal, s, "status_change", {"status": "cancelled"}, reason=reason)
    return s


def open_claims(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    return dict(
        session.execute(  # type: ignore[arg-type]
            select(DeliveryClaim.shipment_id, func.count())
            .where(DeliveryClaim.shipment_id.in_(ids), DeliveryClaim.status.in_(OPEN_CLAIM))
            .group_by(DeliveryClaim.shipment_id)
        ).all()
    )


def close_shipment(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    note: str | None,
    if_match: str | None,
) -> Shipment:
    s = get_shipment(session, principal, shipment_id, MANAGE, lock=True)
    check_if_match(if_match, s.row_version)
    require_active(s, "be closed")
    problems = []
    if s.status not in ARRIVED:
        problems.append("it is not yet delivered or returned")
    if s.status == "delivered" and s.pod_status != "verified":
        problems.append("proof of delivery is not verified")
    if open_claims(session, {s.id}).get(s.id):
        problems.append("a claim is not yet closed (close it once settled or rejected)")
    if problems:
        raise conflict(
            "This shipment cannot be closed: " + "; ".join(problems) + ".",
            "SHIPMENT_NOT_CLOSABLE",
            details={"problems": problems},
        )
    if s.status == "delivered" and s.confirmation_status != "confirmed" and not note:
        raise validation_error(
            "The customer has not confirmed a complete delivery. Add a note to close anyway.",
            "note",
        )
    s.closed_at = datetime.now(UTC)
    s.closed_by = principal.employee_id
    s.close_note = note
    revoke_live_tokens(session, s.id, "Shipment closed")
    audit_change(session, principal, s, "status_change", {"closed": True}, reason=note)
    return s


# --- attention and listing --------------------------------------------------------------------
def attention(s: Shipment, claims: int, now: datetime) -> list[str]:
    if s.cancelled_at is not None or s.closed_at is not None:
        return []
    flags = []
    if s.estimated_delivery_at and s.estimated_delivery_at < now and s.status not in ARRIVED:
        flags.append("overdue")
    if s.status == "delivered" and s.confirmation_status in ("not_requested", "requested"):
        flags.append("awaiting_confirmation")
    if s.confirmation_status in ("discrepancy", "not_received"):
        flags.append("discrepancy")
    if s.status == "delivered" and s.pod_status in ("missing", "rejected"):
        flags.append("pod_missing")
    if s.pod_status == "pending":
        flags.append("pod_to_verify")
    if claims:
        flags.append("claim_open")
    if (
        s.status in ARRIVED
        and (s.status == "returned" or s.pod_status == "verified")
        and not claims
    ):
        flags.append("ready_to_close")
    return flags


def _has_open_claim() -> ColumnElement[bool]:
    return exists().where(
        DeliveryClaim.shipment_id == Shipment.id, DeliveryClaim.status.in_(OPEN_CLAIM)
    )


def _attention_clause(flag: str, now: datetime) -> ColumnElement[bool]:
    active = and_(Shipment.closed_at.is_(None), Shipment.status != "cancelled")
    delivered = Shipment.status == "delivered"
    clauses: dict[str, ColumnElement[bool]] = {
        "overdue": and_(Shipment.estimated_delivery_at < now, Shipment.status.not_in(ARRIVED)),
        "awaiting_confirmation": and_(
            delivered, Shipment.confirmation_status.in_(("not_requested", "requested"))
        ),
        "discrepancy": Shipment.confirmation_status.in_(("discrepancy", "not_received")),
        "pod_missing": and_(delivered, Shipment.pod_status.in_(("missing", "rejected"))),
        "pod_to_verify": Shipment.pod_status == "pending",
        "claim_open": _has_open_claim(),
        "ready_to_close": and_(
            Shipment.status.in_(ARRIVED),
            or_(Shipment.status == "returned", Shipment.pod_status == "verified"),
            ~_has_open_claim(),
        ),
    }
    return and_(active, clauses[flag])


def list_shipments(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    status: list[str] | None,
    attention_flags: list[str] | None,
    state: str | None,
    order_id: uuid.UUID | None,
    dispatch_id: uuid.UUID | None,
    q: str | None,
) -> tuple[list[Shipment], int]:
    query = select(Shipment).where(shipment_filter(session, principal, READ))
    now = datetime.now(UTC)
    if status:
        query = query.where(Shipment.status.in_(status))
    if attention_flags:
        query = query.where(or_(*(_attention_clause(f, now) for f in attention_flags)))
    if state == "open":
        query = query.where(Shipment.closed_at.is_(None), Shipment.status != "cancelled")
    elif state == "closed":
        query = query.where(Shipment.closed_at.is_not(None))
    if dispatch_id is not None:
        query = query.where(Shipment.dispatch_id == dispatch_id)
    if order_id is not None:
        query = query.where(
            Shipment.dispatch_id.in_(select(Dispatch.id).where(Dispatch.sales_order_id == order_id))
        )
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                Shipment.shipment_number.ilike(like),
                Shipment.lr_gr_number.ilike(like),
                Shipment.vehicle_number.ilike(like),
                Shipment.transporter_name.ilike(like),
                Shipment.dispatch_id.in_(
                    select(Dispatch.id)
                    .join(SalesOrder, SalesOrder.id == Dispatch.sales_order_id)
                    .join(Organisation, Organisation.id == SalesOrder.organisation_id)
                    .where(
                        or_(
                            Dispatch.dispatch_number.ilike(like),
                            SalesOrder.order_number.ilike(like),
                            Organisation.legal_name.ilike(like),
                        )
                    )
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.options(selectinload(Shipment.items))
        .order_by(Shipment.created_at.desc(), Shipment.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


# --- output -----------------------------------------------------------------------------------
def link_states(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, LinkState]:
    """The most recent confirmation link per shipment."""
    out: dict[uuid.UUID, LinkState] = {}
    if not ids:
        return out
    now = datetime.now(UTC)
    for t in session.scalars(
        select(ConfirmationToken)
        .where(ConfirmationToken.shipment_id.in_(ids))
        .order_by(ConfirmationToken.created_at)
    ):
        if t.used_at:
            state = "used"
        elif t.revoked_at:
            state = "revoked"
        elif t.expires_at <= now:
            state = "expired"
        else:
            state = "live"
        out[t.shipment_id] = LinkState(
            status=state,  # type: ignore[arg-type]
            expires_at=t.expires_at,
            created_at=t.created_at,
        )
    return out


def lines_out(session: Session, items: list[ShipmentItem]) -> dict[uuid.UUID, ShipmentLineOut]:
    from gbo_api.modules.logistics.models import DispatchItem

    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(
                ProductVariant.id.in_({i.product_variant_id for i in items})
            )
        )
    }
    batches = {
        b.id: b
        for b in session.scalars(
            select(Batch).where(Batch.id.in_({i.batch_id for i in items if i.batch_id}))
        )
    }
    descriptions: dict[uuid.UUID, str | None] = dict(
        session.execute(  # type: ignore[arg-type]
            select(DispatchItem.id, OrderItem.description)
            .join(OrderItem, OrderItem.id == DispatchItem.order_item_id)
            .where(DispatchItem.id.in_({i.dispatch_item_id for i in items}))
        ).all()
    )
    out = {}
    for i in items:
        unit = i.unit or variants[i.product_variant_id].sales_unit
        confirmed = i.quantity_customer_confirmed is not None
        out[i.id] = ShipmentLineOut(
            id=i.id,
            line_no=i.line_no,
            dispatch_item_id=i.dispatch_item_id,
            sku=variants[i.product_variant_id].sku,
            description=descriptions.get(i.dispatch_item_id),
            batch_number=batches[i.batch_id].batch_number if i.batch_id else None,
            dispatched=stock.qty(i.quantity_dispatched, unit),
            customer_received=stock.qty(i.quantity_customer_confirmed, unit)  # type: ignore[arg-type]
            if confirmed
            else None,
            damaged=stock.qty(i.quantity_damaged, unit) if confirmed else None,
            short=stock.qty(i.quantity_short, unit) if confirmed else None,
        )
    return out


def events_out(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, list[TrackingEventOut]]:
    events = list(
        session.scalars(
            select(TrackingEvent)
            .where(TrackingEvent.shipment_id.in_(ids))
            .order_by(TrackingEvent.event_at.desc(), TrackingEvent.recorded_at.desc())
        )
    )
    people = docs.people_for(session, *(e.reported_by for e in events))
    out: dict[uuid.UUID, list[TrackingEventOut]] = defaultdict(list)
    for e in events:
        person = people.get(e.reported_by) if e.reported_by else None
        out[e.shipment_id].append(
            TrackingEventOut(
                id=e.id,
                event_type=e.event_type,
                event_time=e.event_at,
                location_text=e.location_text,
                notes=e.notes,
                source="carrier_api" if e.source in ("api", "transporter") else "manual",
                recorded_by=e.reported_by,
                recorded_by_name=person.full_name
                if person
                else ("Customer" if e.source == "customer" else None),
                recorded_at=e.recorded_at,
            )
        )
    return out


def shipments_out(session: Session, rows: list[Shipment]) -> list[ShipmentOut]:
    if not rows:
        return []
    ids = {s.id for s in rows}
    ds = {
        d.id: d
        for d in session.scalars(
            select(Dispatch).where(Dispatch.id.in_({s.dispatch_id for s in rows}))
        )
    }
    orders = {
        o.id: o
        for o in session.scalars(
            select(SalesOrder).where(SalesOrder.id.in_({d.sales_order_id for d in ds.values()}))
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
            select(Facility).where(Facility.id.in_({d.facility_id for d in ds.values()}))
        )
    }
    lines = lines_out(session, [i for s in rows for i in s.items])
    events = events_out(session, ids)
    claims = open_claims(session, ids)
    links = link_states(session, ids)
    people = docs.people_for(session, *(s.created_by for s in rows), *(s.closed_by for s in rows))
    now = datetime.now(UTC)
    out = []
    for s in rows:
        d = ds[s.dispatch_id]
        order = orders[d.sales_order_id]
        out.append(
            ShipmentOut(
                id=s.id,
                shipment_number=s.shipment_number,
                dispatch_id=d.id,
                dispatch_number=d.dispatch_number,
                order_id=order.id,
                order_number=order.order_number,
                organisation_id=order.organisation_id,
                organisation_name=orgs[order.organisation_id].legal_name,
                facility_name=facilities[d.facility_id].facility_name,
                transporter_id=s.transporter_id,
                transporter_name=s.transporter_name or "",
                transport_mode=s.transport_mode,
                vehicle_number=s.vehicle_number,
                driver_phone=s.driver_phone,
                lr_number=s.lr_gr_number,
                tracking_mode="manual",
                tracking_reference=s.tracking_reference,
                dispatched_at=s.dispatch_at,
                expected_delivery_at=s.estimated_delivery_at,
                delivered_at=s.delivered_at,
                notes=s.notes,
                status=s.status,  # type: ignore[arg-type]
                confirmation_status=s.confirmation_status,  # type: ignore[arg-type]
                pod_status=s.pod_status,  # type: ignore[arg-type]
                open_claims=claims.get(s.id, 0),
                attention=attention(s, claims.get(s.id, 0), now),  # type: ignore[arg-type]
                confirmation_link=links.get(s.id),
                items=[lines[i.id] for i in s.items],
                tracking_events=events.get(s.id, []),
                closed_at=s.closed_at,
                closed_by=people.get(s.closed_by) if s.closed_by else None,
                close_note=s.close_note,
                cancelled_at=s.cancelled_at,
                cancel_reason=s.cancel_reason,
                created_by=people.get(s.created_by) if s.created_by else None,
                created_at=s.created_at,
                updated_at=s.updated_at,
                version=s.row_version,
            )
        )
    return out


def for_dispatches(session: Session, dispatch_ids: set[uuid.UUID]) -> dict[uuid.UUID, Shipment]:
    if not dispatch_ids:
        return {}
    return {
        s.dispatch_id: s
        for s in session.scalars(
            select(Shipment).where(
                Shipment.dispatch_id.in_(dispatch_ids), Shipment.status != "cancelled"
            )
        )
    }


# --- issues -----------------------------------------------------------------------------------
def create_issue(
    session: Session, principal: Principal, shipment_id: uuid.UUID, data: LogisticsIssueCreate
) -> LogisticsIssue:
    s = get_shipment(session, principal, shipment_id, MANAGE)
    if s.cancelled_at is not None:
        raise conflict("A cancelled shipment cannot take issues.", "SHIPMENT_CANCELLED")
    issue = LogisticsIssue(
        shipment_id=s.id,
        issue_type=data.issue_type,
        severity=data.severity,
        description=data.description,
        affected_items=data.affected_items,
        owner_employee_id=principal.employee_id,
        reported_by=principal.employee_id,
        status="open",
    )
    session.add(issue)
    session.flush()
    audit.record(
        session,
        entity="logistics.logistics_issues",
        action="insert",
        record_id=issue.id,
        actor_employee_id=principal.employee_id,
        new={"shipment_id": s.id, "issue_type": issue.issue_type, "severity": issue.severity},
    )
    return issue


def update_issue(
    session: Session,
    principal: Principal,
    issue_id: uuid.UUID,
    data: LogisticsIssuePatch,
    if_match: str | None,
) -> LogisticsIssue:
    issue = session.get(LogisticsIssue, issue_id, with_for_update=True)
    if issue is None:
        raise not_found("Issue not found.")
    get_shipment(session, principal, issue.shipment_id, MANAGE)
    check_if_match(if_match, issue.row_version)
    if issue.status == "closed":
        raise conflict("A closed issue cannot be changed.", "INVALID_STATUS")
    old = {"status": issue.status, "severity": issue.severity}
    fields = data.model_fields_set
    new_status: IssueStatus | None = data.status if "status" in fields else None
    if new_status in ("resolved", "closed") and not (
        data.resolution_notes or issue.resolution_notes
    ):
        raise validation_error("Say how the issue was resolved.", "resolution_notes")
    if new_status is not None:
        issue.status = new_status
        if new_status in ("resolved", "closed") and issue.resolved_at is None:
            issue.resolved_at = datetime.now(UTC)
        elif new_status not in ("resolved", "closed"):
            issue.resolved_at = None
    if "severity" in fields and data.severity:
        issue.severity = data.severity
    if "resolution_notes" in fields:
        issue.resolution_notes = data.resolution_notes
    session.flush()
    audit.record(
        session,
        entity="logistics.logistics_issues",
        action="update",
        record_id=issue.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new={"status": issue.status, "severity": issue.severity},
    )
    return issue


def list_issues(session: Session, shipment_id: uuid.UUID) -> list[LogisticsIssue]:
    return list(
        session.scalars(
            select(LogisticsIssue)
            .where(LogisticsIssue.shipment_id == shipment_id)
            .order_by(LogisticsIssue.reported_at.desc())
        )
    )


def issues_out(session: Session, rows: list[LogisticsIssue]) -> list[LogisticsIssueOut]:
    people = docs.people_for(session, *(i.reported_by for i in rows))
    return [
        LogisticsIssueOut(
            id=i.id,
            shipment_id=i.shipment_id,
            issue_type=i.issue_type,
            severity=i.severity,
            description=i.description,
            affected_items=i.affected_items,
            status=i.status,  # type: ignore[arg-type]
            resolution_notes=i.resolution_notes,
            reported_by=people.get(i.reported_by) if i.reported_by else None,
            reported_at=i.reported_at,
            resolved_at=i.resolved_at,
            version=i.row_version,
        )
        for i in rows
    ]
