"""Facilities, batches, stock views, receipts, transfers and adjustments (ADR 0007)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.inventory.models import Batch, Facility, StockAdjustment, StockMovement
from gbo_api.modules.inventory.schemas import (
    AdjustmentCreate,
    AdjustmentDecision,
    AdjustmentOut,
    BatchCreate,
    BatchOut,
    BatchQualityIn,
    BatchStock,
    FacilityCreate,
    FacilityOut,
    FacilityPatch,
    MovementOut,
    ReceiptCreate,
    StockAvailability,
    StockRow,
    TransferCreate,
)
from gbo_api.modules.manufacturing.gate import check_release
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import Product, ProductVariant
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, forbidden, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

READ = "inventory.read"
FACILITIES = "inventory.facilities.manage"
BATCHES = "inventory.batches.manage"
QUALITY = "inventory.batches.quality"
RECEIVE = "inventory.stock.receive"
TRANSFER = "inventory.stock.transfer"
ADJ_REQUEST = "inventory.adjustments.request"
ADJ_APPROVE = "inventory.adjustments.approve"


# --- facilities ------------------------------------------------------------------------------
def facility_out(f: Facility) -> FacilityOut:
    return FacilityOut(
        id=f.id,
        code=f.facility_code,
        name=f.facility_name,
        facility_type=f.facility_type,
        active=f.is_active,
        version=f.row_version,
    )


def list_facilities(session: Session, principal: Principal, permission: str) -> list[Facility]:
    return list(
        session.scalars(
            select(Facility)
            .where(stock.facility_filter(principal, permission, Facility.id))
            .order_by(Facility.is_active.desc(), Facility.facility_name)
        )
    )


def _facility_snapshot(f: Facility) -> dict[str, Any]:
    return {
        "facility_code": f.facility_code,
        "facility_name": f.facility_name,
        "facility_type": f.facility_type,
        "is_active": f.is_active,
    }


def create_facility(session: Session, principal: Principal, data: FacilityCreate) -> Facility:
    code = data.code.upper()
    if session.scalar(select(Facility.id).where(func.upper(Facility.facility_code) == code)):
        raise conflict(f"Facility code {code} is already used.", "DUPLICATE_FACILITY")
    facility = Facility(
        facility_code=code,
        facility_name=data.name,
        facility_type=data.facility_type,
        is_active=data.active,
    )
    session.add(facility)
    session.flush()
    audit.record(
        session,
        entity="inventory.facilities",
        action="insert",
        record_id=facility.id,
        actor_employee_id=principal.employee_id,
        new=_facility_snapshot(facility),
    )
    return facility


def update_facility(
    session: Session,
    principal: Principal,
    facility_id: uuid.UUID,
    data: FacilityPatch,
    if_match: str | None,
) -> Facility:
    facility = session.get(Facility, facility_id, with_for_update=True)
    if facility is None:
        raise not_found("Facility not found.")
    check_if_match(if_match, facility.row_version)
    old = _facility_snapshot(facility)
    if data.name is not None:
        facility.facility_name = data.name
    if data.facility_type is not None:
        facility.facility_type = data.facility_type
    if data.active is not None:
        facility.is_active = data.active
    session.flush()
    audit.record(
        session,
        entity="inventory.facilities",
        action="update",
        record_id=facility.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=_facility_snapshot(facility),
    )
    return facility


# --- batches ---------------------------------------------------------------------------------
def batches_out(session: Session, rows: list[Batch]) -> list[BatchOut]:
    products = {
        p.id: p
        for p in session.scalars(
            select(Product).where(Product.id.in_({b.product_id for b in rows}))
        )
    }
    people = docs.people_for(session, *(b.quality_decided_by for b in rows))
    today = docs.today()
    out = []
    for b in rows:
        product = products[b.product_id]
        out.append(
            BatchOut(
                id=b.id,
                batch_number=b.batch_number,
                product_id=b.product_id,
                product_name=product.product_name,
                sku=product.sku,
                manufacturing_facility_id=b.manufacturing_facility_id,
                manufacture_date=b.manufactured_on,
                expiry_date=b.expiry_date,
                status=b.quality_status,
                expired=b.expiry_date is not None and b.expiry_date < today,
                notes=b.notes,
                quality_decided_by=people.get(b.quality_decided_by)
                if b.quality_decided_by
                else None,
                quality_decided_at=b.quality_decided_at,
                quality_note=b.quality_note,
                created_at=b.created_at,
                version=b.row_version,
            )
        )
    return out


def list_batches(
    session: Session,
    page: PageParams,
    *,
    q: str | None,
    product_id: uuid.UUID | None,
    status: list[str] | None,
) -> tuple[list[Batch], int]:
    query = select(Batch)
    if product_id is not None:
        query = query.where(Batch.product_id == product_id)
    if status:
        query = query.where(Batch.quality_status.in_(status))
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                Batch.batch_number.ilike(like),
                Batch.product_id.in_(
                    select(Product.id).where(
                        or_(Product.sku.ilike(like), Product.product_name.ilike(like))
                    )
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Batch.created_at.desc(), Batch.id).offset(page.offset).limit(page.page_size)
    ).all()
    return list(rows), total


def get_batch(session: Session, batch_id: uuid.UUID, *, lock: bool = False) -> Batch:
    batch = session.get(Batch, batch_id, with_for_update=lock or None)
    if batch is None:
        raise not_found("Batch not found.")
    return batch


def create_batch(session: Session, principal: Principal, data: BatchCreate) -> Batch:
    product = session.get(Product, data.product_id)
    if product is None:
        raise stock.validation_error("Product not found.", "product_id")
    if not product.is_batch_tracked:
        raise stock.validation_error(f"{product.sku} is not batch-tracked.", "product_id")
    if data.manufacturing_facility_id is not None:
        stock.require_facility(
            session,
            principal,
            BATCHES,
            data.manufacturing_facility_id,
            field="manufacturing_facility_id",
            active=False,
        )
    number = data.batch_number.upper()
    duplicate = session.scalar(
        select(Batch.id).where(
            Batch.product_id == product.id, func.upper(Batch.batch_number) == number
        )
    )
    if duplicate:
        raise conflict(f"Batch {number} already exists for {product.sku}.", "DUPLICATE_BATCH")
    batch = Batch(
        product_id=product.id,
        batch_number=number,
        manufacturing_facility_id=data.manufacturing_facility_id,
        manufactured_on=data.manufacture_date,
        expiry_date=data.expiry_date,
        notes=data.notes,
        quality_status="pending",
        created_by=principal.employee_id,
    )
    session.add(batch)
    try:
        session.flush()
    except IntegrityError as exc:  # concurrent duplicate
        raise conflict(f"Batch {number} already exists.", "DUPLICATE_BATCH") from exc
    audit.record(
        session,
        entity="inventory.batches",
        action="insert",
        record_id=batch.id,
        actor_employee_id=principal.employee_id,
        new={
            "product_id": product.id,
            "batch_number": number,
            "manufactured_on": data.manufacture_date,
            "expiry_date": data.expiry_date,
            "quality_status": "pending",
        },
    )
    return batch


def set_quality(
    session: Session,
    principal: Principal,
    batch_id: uuid.UUID,
    data: BatchQualityIn,
    if_match: str | None,
) -> Batch:
    batch = get_batch(session, batch_id, lock=True)
    check_if_match(if_match, batch.row_version)
    if batch.quality_status == data.status:
        raise conflict(f"Batch is already {data.status}.", "INVALID_STATUS")
    if data.status == "released":
        check_release(session, batch.id, principal.employee_id)  # production batches need QC
    old = batch.quality_status
    batch.quality_status = data.status
    batch.quality_decided_by = principal.employee_id
    batch.quality_decided_at = datetime.now(UTC)
    batch.quality_note = data.note
    session.flush()
    audit.record(
        session,
        entity="inventory.batches",
        action="status_change",
        record_id=batch.id,
        actor_employee_id=principal.employee_id,
        old={"quality_status": old},
        new={"quality_status": data.status},
        reason=data.note,
    )
    return batch


# --- stock views -----------------------------------------------------------------------------
def _batch_stock(
    b: Batch | None, unit: str, on_hand: Decimal, held: Decimal, today: date
) -> BatchStock:
    usable = b is None or stock.batch_problem(b, today) is None
    available = max(on_hand - held, Decimal(0)) if usable else Decimal(0)
    return BatchStock(
        batch_id=b.id if b else None,
        batch_number=b.batch_number if b else None,
        status=b.quality_status if b else None,
        expiry_date=b.expiry_date if b else None,
        expired=bool(b and b.expiry_date and b.expiry_date < today),
        on_hand=stock.qty(on_hand, unit),
        reserved=stock.qty(held, unit),
        available=stock.qty(available, unit),
    )


def _lookups(
    session: Session, balances: list[stock.Balance]
) -> tuple[dict[uuid.UUID, Facility], dict[uuid.UUID, ProductVariant], dict[uuid.UUID, Batch]]:
    facilities = {
        f.id: f
        for f in session.scalars(
            select(Facility).where(Facility.id.in_({b.facility_id for b in balances}))
        )
    }
    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(ProductVariant.id.in_({b.variant_id for b in balances}))
        )
    }
    batch_ids = {b.batch_id for b in balances if b.batch_id}
    batches = {b.id: b for b in session.scalars(select(Batch).where(Batch.id.in_(batch_ids)))}
    return facilities, variants, batches


def stock_rows(
    session: Session,
    principal: Principal,
    *,
    facility_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    variant_id: uuid.UUID | None,
    q: str | None,
) -> list[StockRow]:
    where: list[ColumnElement[bool]] = [
        stock.facility_filter(principal, READ, StockMovement.facility_id)
    ]
    if facility_id is not None:
        where.append(StockMovement.facility_id == facility_id)
    if product_id is not None:
        where.append(StockMovement.product_id == product_id)
    if variant_id is not None:
        where.append(StockMovement.product_variant_id == variant_id)
    if q:
        like = f"%{q.strip()}%"
        where.append(
            or_(
                StockMovement.product_variant_id.in_(
                    select(ProductVariant.id).where(
                        or_(ProductVariant.sku.ilike(like), ProductVariant.variant_name.ilike(like))
                    )
                ),
                StockMovement.product_id.in_(
                    select(Product.id).where(
                        or_(Product.sku.ilike(like), Product.product_name.ilike(like))
                    )
                ),
            )
        )
    balances = stock.balances(session, where)
    facilities, variants, batches = _lookups(session, balances)
    today = docs.today()
    grouped: dict[tuple[uuid.UUID, uuid.UUID], list[stock.Balance]] = defaultdict(list)
    for bal in balances:
        grouped[(bal.facility_id, bal.variant_id)].append(bal)
    rows = []
    for (fid, vid), parts in grouped.items():
        variant = variants[vid]
        unit = variant.sales_unit
        per_batch = sorted(
            (
                _batch_stock(
                    batches.get(p.batch_id) if p.batch_id else None,
                    unit,
                    p.on_hand,
                    p.reserved,
                    today,
                )
                for p in parts
            ),
            key=lambda s: (s.expiry_date or date.max, s.batch_number or ""),
        )
        on_hand_total = sum((p.on_hand for p in parts), Decimal(0))
        reserved_total = sum((p.reserved for p in parts), Decimal(0))
        available_total = sum((Decimal(s.available.value) for s in per_batch), Decimal(0))
        rows.append(
            StockRow(
                facility_id=fid,
                facility_name=facilities[fid].facility_name,
                product_id=variant.product_id,
                product_name=variant.product.product_name,
                variant_id=vid,
                variant_name=variant.variant_name,
                sku=variant.sku,
                on_hand=stock.qty(on_hand_total, unit),
                reserved=stock.qty(reserved_total, unit),
                available=stock.qty(available_total, unit),
                batches=per_batch,
            )
        )
    rows.sort(key=lambda r: (r.facility_name, r.product_name, r.variant_name))
    return rows


def availability(
    session: Session,
    principal: Principal,
    *,
    product_id: uuid.UUID | None,
    variant_id: uuid.UUID | None,
    facility_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
) -> StockAvailability:
    if variant_id is None:
        if product_id is None:
            raise stock.validation_error("Give product_id or variant_id.", "product_id")
        ids = list(
            session.scalars(
                select(ProductVariant.id).where(ProductVariant.product_id == product_id)
            )
        )
        if len(ids) != 1:
            raise stock.validation_error(
                "This product has several pack sizes; give variant_id.", "variant_id"
            )
        variant_id = ids[0]
    variant = stock.load_variant(session, variant_id)
    if product_id is not None and variant.product_id != product_id:
        raise stock.validation_error("variant_id does not belong to product_id.", "variant_id")
    if facility_id is not None and not stock.facility_allowed(principal, READ, facility_id):
        raise not_found("Facility not found.")
    rows = stock_rows(
        session, principal, facility_id=facility_id, product_id=None, variant_id=variant.id, q=None
    )
    unit = variant.sales_unit
    parts = [b for r in rows for b in r.batches if batch_id is None or b.batch_id == batch_id]
    # The same batch can sit at several facilities: merge them.
    merged: dict[uuid.UUID | None, BatchStock] = {}
    for part in parts:
        if part.batch_id in merged:
            m = merged[part.batch_id]
            for field in ("on_hand", "reserved", "available"):
                combined = Decimal(getattr(m, field).value) + Decimal(getattr(part, field).value)
                setattr(m, field, stock.qty(combined, unit))
        else:
            merged[part.batch_id] = part.model_copy(deep=True)
    batches = list(merged.values())

    def total(field: str) -> Decimal:
        return sum((Decimal(getattr(b, field).value) for b in batches), Decimal(0))

    return StockAvailability(
        product_id=variant.product_id,
        variant_id=variant.id,
        facility_id=facility_id,
        on_hand=stock.qty(total("on_hand"), unit),
        reserved=stock.qty(total("reserved"), unit),
        available=stock.qty(total("available"), unit),
        as_of=datetime.now(UTC),
        batches=batches,
    )


# --- ledger ----------------------------------------------------------------------------------
def list_movements(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    facility_id: uuid.UUID | None,
    variant_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    movement_type: str | None,
    from_date: date | None,
    to_date: date | None,
) -> tuple[list[StockMovement], int]:
    query = select(StockMovement).where(
        stock.facility_filter(principal, READ, StockMovement.facility_id)
    )
    if facility_id is not None:
        query = query.where(StockMovement.facility_id == facility_id)
    if variant_id is not None:
        query = query.where(StockMovement.product_variant_id == variant_id)
    if batch_id is not None:
        query = query.where(StockMovement.batch_id == batch_id)
    if movement_type is not None:
        sql_type, direction = stock.FROM_API[movement_type]
        query = query.where(
            StockMovement.movement_type == sql_type, StockMovement.direction == direction
        )
    if from_date is not None:
        query = query.where(func.date(StockMovement.occurred_at) >= from_date)
    if to_date is not None:
        query = query.where(func.date(StockMovement.occurred_at) <= to_date)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(StockMovement.occurred_at.desc(), StockMovement.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def movements_out(session: Session, rows: list[StockMovement]) -> list[MovementOut]:
    from gbo_api.modules.logistics.models import Dispatch  # avoid an import cycle

    facilities = {
        f.id: f
        for f in session.scalars(
            select(Facility).where(Facility.id.in_({m.facility_id for m in rows}))
        )
    }
    variant_ids = {m.product_variant_id for m in rows if m.product_variant_id}
    variants = {
        v.id: v
        for v in session.scalars(select(ProductVariant).where(ProductVariant.id.in_(variant_ids)))
    }
    batch_ids = {m.batch_id for m in rows if m.batch_id}
    batches = {b.id: b for b in session.scalars(select(Batch).where(Batch.id.in_(batch_ids)))}
    refs: dict[uuid.UUID, str] = {}
    dispatch_ids = {
        m.reference_id for m in rows if m.reference_type == "dispatch" and m.reference_id
    }
    for did, number in session.execute(
        select(Dispatch.id, Dispatch.dispatch_number).where(Dispatch.id.in_(dispatch_ids))
    ):
        refs[did] = number
    adj_ids = {m.reference_id for m in rows if m.reference_type == "adjustment" and m.reference_id}
    for aid, number in session.execute(
        select(StockAdjustment.id, StockAdjustment.adjustment_number).where(
            StockAdjustment.id.in_(adj_ids)
        )
    ):
        refs[aid] = number
    people = docs.people_for(session, *(m.created_by for m in rows))
    out = []
    for m in rows:
        variant = variants.get(m.product_variant_id) if m.product_variant_id else None
        batch = batches.get(m.batch_id) if m.batch_id else None
        out.append(
            MovementOut(
                id=m.id,
                facility_id=m.facility_id,
                facility_name=facilities[m.facility_id].facility_name,
                product_id=m.product_id,
                variant_id=m.product_variant_id,
                sku=variant.sku if variant else None,
                variant_name=variant.variant_name if variant else None,
                batch_id=m.batch_id,
                batch_number=batch.batch_number if batch else None,
                movement_type=stock.api_movement_type(m.movement_type, m.direction),
                direction=m.direction,  # type: ignore[arg-type]
                quantity=stock.qty(m.quantity, m.unit or (variant.sales_unit if variant else "")),
                reference_type=m.reference_type,
                reference_id=m.reference_id,
                reference_number=refs.get(m.reference_id) if m.reference_id else None,
                notes=m.notes,
                recorded_at=m.occurred_at,
                created_by=people.get(m.created_by) if m.created_by else None,
            )
        )
    return out


def _unit_check(variant: ProductVariant, unit: str | None) -> None:
    if unit is not None and unit != variant.sales_unit:
        raise stock.validation_error(
            f"{variant.sku} is counted in {variant.sales_unit}.", "quantity.unit"
        )


def receive(session: Session, principal: Principal, data: ReceiptCreate) -> list[StockMovement]:
    facility = stock.require_facility(session, principal, RECEIVE, data.facility_id)
    variant = stock.load_variant(session, data.variant_id)
    _unit_check(variant, data.quantity.unit)
    batch = stock.resolve_batch(session, variant.product, data.batch_id)
    notes = data.reference + (f" — {data.notes}" if data.notes else "")
    return [
        stock.post(
            session,
            principal,
            facility_id=facility.id,
            variant=variant,
            batch_id=batch.id if batch else None,
            movement_type="receipt",
            direction="in",
            quantity=data.quantity.value,
            reference_type="receipt",
            reference_id=None,
            notes=notes,
        )
    ]


def transfer(session: Session, principal: Principal, data: TransferCreate) -> list[StockMovement]:
    source = stock.require_facility(
        session, principal, TRANSFER, data.from_facility_id, field="from_facility_id"
    )
    target = stock.require_facility(
        session, principal, TRANSFER, data.to_facility_id, field="to_facility_id"
    )
    variant = stock.load_variant(session, data.variant_id)
    _unit_check(variant, data.quantity.unit)
    batch = stock.resolve_batch(session, variant.product, data.batch_id)
    batch_id = batch.id if batch else None
    stock.lock(session, source.id, variant.id)
    have = stock.free(session, source.id, variant.id, batch_id)
    if have < data.quantity.value:
        raise stock.insufficient(data.quantity.value, have, variant.sales_unit, variant.sku, batch)
    transfer_id = uuid.uuid4()
    note = f"{source.facility_code} → {target.facility_code}" + (
        f" — {data.notes}" if data.notes else ""
    )
    common: dict[str, Any] = {
        "variant": variant,
        "batch_id": batch_id,
        "quantity": data.quantity.value,
        "reference_type": "transfer",
        "reference_id": transfer_id,
        "notes": note,
    }
    return [
        stock.post(
            session,
            principal,
            facility_id=source.id,
            movement_type="transfer_out",
            direction="out",
            **common,
        ),
        stock.post(
            session,
            principal,
            facility_id=target.id,
            movement_type="transfer_in",
            direction="in",
            **common,
        ),
    ]


# --- adjustments -----------------------------------------------------------------------------
def adjustments_out(session: Session, rows: list[StockAdjustment]) -> list[AdjustmentOut]:
    facilities = {
        f.id: f
        for f in session.scalars(
            select(Facility).where(Facility.id.in_({a.facility_id for a in rows}))
        )
    }
    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(
                ProductVariant.id.in_({a.product_variant_id for a in rows})
            )
        )
    }
    batches = {
        b.id: b
        for b in session.scalars(
            select(Batch).where(Batch.id.in_({a.batch_id for a in rows if a.batch_id}))
        )
    }
    people = docs.people_for(
        session, *(a.requested_by for a in rows), *(a.decided_by for a in rows)
    )
    out = []
    for a in rows:
        variant = variants[a.product_variant_id]
        batch = batches.get(a.batch_id) if a.batch_id else None
        out.append(
            AdjustmentOut(
                id=a.id,
                adjustment_number=a.adjustment_number,
                facility_id=a.facility_id,
                facility_name=facilities[a.facility_id].facility_name,
                product_id=a.product_id,
                variant_id=a.product_variant_id,
                sku=variant.sku,
                product_name=variant.product.product_name,
                variant_name=variant.variant_name,
                batch_id=a.batch_id,
                batch_number=batch.batch_number if batch else None,
                direction=a.direction,  # type: ignore[arg-type]
                quantity=stock.qty(a.quantity, a.unit or variant.sales_unit),
                reason=a.reason,
                status=a.status,  # type: ignore[arg-type]
                requested_by=people.get(a.requested_by),
                requested_at=a.requested_at,
                decided_by=people.get(a.decided_by) if a.decided_by else None,
                decided_at=a.decided_at,
                decision_note=a.decision_note,
                movement_id=a.movement_id,
                version=a.row_version,
            )
        )
    return out


def list_adjustments(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    status: list[str] | None,
    facility_id: uuid.UUID | None,
) -> tuple[list[StockAdjustment], int]:
    visible = or_(
        stock.facility_filter(principal, READ, StockAdjustment.facility_id)
        if principal.has_permission(READ)
        else StockAdjustment.requested_by == principal.employee_id,
        StockAdjustment.requested_by == principal.employee_id,
    )
    query = select(StockAdjustment).where(visible)
    if status:
        query = query.where(StockAdjustment.status.in_(status))
    if facility_id is not None:
        query = query.where(StockAdjustment.facility_id == facility_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(StockAdjustment.requested_at.desc(), StockAdjustment.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def get_adjustment(
    session: Session, principal: Principal, adjustment_id: uuid.UUID, *, lock: bool = False
) -> StockAdjustment:
    adj = session.get(StockAdjustment, adjustment_id, with_for_update=lock or None)
    if adj is None:
        raise not_found("Adjustment not found.")
    own = adj.requested_by == principal.employee_id
    if not own and not any(
        principal.has_permission(p) and stock.facility_allowed(principal, p, adj.facility_id)
        for p in (READ, ADJ_APPROVE)
    ):
        raise not_found("Adjustment not found.")
    return adj


def request_adjustment(
    session: Session, principal: Principal, data: AdjustmentCreate
) -> StockAdjustment:
    facility = stock.require_facility(session, principal, ADJ_REQUEST, data.facility_id)
    variant = stock.load_variant(session, data.variant_id)
    _unit_check(variant, data.quantity.unit)
    batch = stock.resolve_batch(session, variant.product, data.batch_id)
    if data.direction == "out":
        have = stock.free(session, facility.id, variant.id, batch.id if batch else None)
        if have < data.quantity.value:
            raise stock.insufficient(
                data.quantity.value, have, variant.sales_unit, variant.sku, batch
            )
    adj = StockAdjustment(
        adjustment_number=next_document_number(session, "stock_adjustment", "ADJ"),
        facility_id=facility.id,
        product_id=variant.product_id,
        product_variant_id=variant.id,
        batch_id=batch.id if batch else None,
        direction=data.direction,
        quantity=data.quantity.value,
        unit=variant.sales_unit,
        reason=data.reason,
        status="pending",
        requested_by=principal.employee_id,
    )
    session.add(adj)
    session.flush()
    audit.record(
        session,
        entity="inventory.stock_adjustments",
        action="insert",
        record_id=adj.id,
        actor_employee_id=principal.employee_id,
        new={
            "adjustment_number": adj.adjustment_number,
            "facility_id": facility.id,
            "product_variant_id": variant.id,
            "batch_id": adj.batch_id,
            "direction": adj.direction,
            "quantity": adj.quantity,
        },
        reason=data.reason,
    )
    return adj


def _require_pending(adj: StockAdjustment) -> None:
    if adj.status != "pending":
        raise conflict(f"This adjustment is already {adj.status}.", "STALE")


def decide_adjustment(
    session: Session,
    principal: Principal,
    adjustment_id: uuid.UUID,
    data: AdjustmentDecision,
    if_match: str | None,
) -> StockAdjustment:
    adj = get_adjustment(session, principal, adjustment_id, lock=True)
    if not stock.facility_allowed(principal, ADJ_APPROVE, adj.facility_id):
        raise not_found("Adjustment not found.")
    check_if_match(if_match, adj.row_version)
    _require_pending(adj)
    if adj.requested_by == principal.employee_id:
        raise forbidden("You cannot decide your own adjustment request.", code="SELF_APPROVAL")
    movement_id: uuid.UUID | None = None
    if data.decision == "approve":
        variant = stock.load_variant(session, adj.product_variant_id)
        batch = session.get(Batch, adj.batch_id) if adj.batch_id else None
        stock.lock(session, adj.facility_id, variant.id)
        if adj.direction == "out":
            have = stock.free(session, adj.facility_id, variant.id, adj.batch_id)
            if have < adj.quantity:
                raise stock.insufficient(adj.quantity, have, variant.sales_unit, variant.sku, batch)
        movement = stock.post(
            session,
            principal,
            facility_id=adj.facility_id,
            variant=variant,
            batch_id=adj.batch_id,
            movement_type="adjustment",
            direction=adj.direction,
            quantity=adj.quantity,
            reference_type="adjustment",
            reference_id=adj.id,
            notes=adj.reason,
        )
        movement_id = movement.id
    # Set decision fields together: the table checks they agree with the status.
    adj.decided_by = principal.employee_id
    adj.decided_at = datetime.now(UTC)
    adj.decision_note = data.note
    adj.movement_id = movement_id
    adj.status = "approved" if movement_id else "rejected"
    session.flush()
    audit.record(
        session,
        entity="inventory.stock_adjustments",
        action="status_change",
        record_id=adj.id,
        actor_employee_id=principal.employee_id,
        old={"status": "pending"},
        new={"status": adj.status, "movement_id": adj.movement_id},
        reason=data.note,
    )
    return adj


def cancel_adjustment(
    session: Session, principal: Principal, adjustment_id: uuid.UUID, if_match: str | None
) -> StockAdjustment:
    adj = get_adjustment(session, principal, adjustment_id, lock=True)
    check_if_match(if_match, adj.row_version)
    _require_pending(adj)
    if adj.requested_by != principal.employee_id:
        raise forbidden("Only the requester can withdraw an adjustment.")
    adj.status = "cancelled"
    adj.decided_at = datetime.now(UTC)
    session.flush()
    audit.record(
        session,
        entity="inventory.stock_adjustments",
        action="status_change",
        record_id=adj.id,
        actor_employee_id=principal.employee_id,
        old={"status": "pending"},
        new={"status": "cancelled"},
    )
    return adj
