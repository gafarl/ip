"""The stock ledger: balances, availability, locking and posting (ADR 0007).

On hand  = movements in - movements out, per facility, variant and batch.
Free     = on hand - active reservations (may be taken by transfers and adjustments).
Available = free, but only in a released, unexpired batch (or with no batch for a
            product that is not batch-tracked). Reservations and dispatches need this.

Every operation that reserves or removes stock first takes a transaction-scoped
advisory lock on (facility, variant), so concurrent requests cannot both take the
last units.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, case, func, select, text, true
from sqlalchemy.orm import InstrumentedAttribute, Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory.models import Batch, Facility, StockMovement, StockReservation
from gbo_api.modules.sales.models import Product, ProductVariant
from gbo_api.modules.sales.schemas import Quantity
from gbo_api.shared.errors import ApiError, conflict

ZERO = Decimal(0)

# SQL movement type + direction <-> the spec's movement types.
_TO_API = {
    ("receipt", "in"): "receipt",
    ("issue", "out"): "dispatch",
    ("transfer_in", "in"): "transfer_in",
    ("transfer_out", "out"): "transfer_out",
    ("production_in", "in"): "production_output",
    ("production_out", "out"): "production_consumption",
    ("adjustment", "in"): "adjustment_in",
    ("adjustment", "out"): "adjustment_out",
    ("return", "in"): "return_in",
}
FROM_API = {api: sql for sql, api in _TO_API.items()}


def api_movement_type(movement_type: str, direction: str) -> str:
    return _TO_API.get((movement_type, direction), movement_type)


def qty(value: Decimal, unit: str) -> Quantity:
    return Quantity(value=f"{value.normalize():f}" if value else "0", unit=unit)


def validation_error(message: str, field: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message, details={"field": field})


# --- scope -----------------------------------------------------------------------------------
def facility_filter(
    principal: Principal, permission: str, column: InstrumentedAttribute[uuid.UUID]
) -> ColumnElement[bool]:
    """Facility-scoped grants limit the facilities; any other scope reaches all of them."""
    scope = principal.scope_for(permission)
    if scope.company or scope.territory_ids or scope.department_ids or scope.assigned_only_for:
        return true()
    return column.in_(scope.facility_ids)


def facility_allowed(principal: Principal, permission: str, facility_id: uuid.UUID) -> bool:
    scope = principal.scope_for(permission)
    if scope.company or scope.territory_ids or scope.department_ids or scope.assigned_only_for:
        return True
    return facility_id in scope.facility_ids


def require_facility(
    session: Session,
    principal: Principal,
    permission: str,
    facility_id: uuid.UUID,
    *,
    field: str = "facility_id",
    active: bool = True,
) -> Facility:
    facility = session.get(Facility, facility_id)
    if facility is None or not facility_allowed(principal, permission, facility_id):
        raise validation_error("Facility not found or outside your access.", field)
    if active and not facility.is_active:
        raise conflict("This facility is inactive.", "FACILITY_INACTIVE")
    return facility


# --- products and batches ------------------------------------------------------------------
def load_variant(
    session: Session, variant_id: uuid.UUID, field: str = "variant_id"
) -> ProductVariant:
    variant = session.get(ProductVariant, variant_id)
    if variant is None:
        raise validation_error("Product variant not found.", field)
    return variant


def batch_problem(batch: Batch, on: date) -> str | None:
    """Why stock in this batch cannot be reserved or dispatched, or None."""
    if batch.quality_status != "released":
        return f"Batch {batch.batch_number} is {batch.quality_status}, not released."
    if batch.expiry_date is not None and batch.expiry_date < on:
        return f"Batch {batch.batch_number} expired on {batch.expiry_date.isoformat()}."
    return None


def resolve_batch(
    session: Session, product: Product, batch_id: uuid.UUID | None, field: str = "batch_id"
) -> Batch | None:
    """Batch-tracked products need a batch of that product; others take none."""
    if not product.is_batch_tracked:
        if batch_id is not None:
            raise validation_error(f"{product.sku} is not batch-tracked; leave batch empty.", field)
        return None
    if batch_id is None:
        raise validation_error(f"{product.sku} is batch-tracked; choose a batch.", field)
    batch = session.get(Batch, batch_id)
    if batch is None or batch.product_id != product.id:
        raise validation_error("Batch not found for this product.", field)
    return batch


# --- locking and balances ------------------------------------------------------------------
def lock(session: Session, facility_id: uuid.UUID, variant_id: uuid.UUID) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"stock:{facility_id}:{variant_id}"},
    )


def lock_many(session: Session, keys: set[tuple[uuid.UUID, uuid.UUID]]) -> None:
    for facility_id, variant_id in sorted(keys, key=lambda k: (str(k[0]), str(k[1]))):
        lock(session, facility_id, variant_id)


_SIGNED = case(
    (StockMovement.direction == "in", StockMovement.quantity), else_=-StockMovement.quantity
)


def on_hand(
    session: Session, facility_id: uuid.UUID, variant_id: uuid.UUID, batch_id: uuid.UUID | None
) -> Decimal:
    value = session.scalar(
        select(func.coalesce(func.sum(_SIGNED), 0)).where(
            StockMovement.facility_id == facility_id,
            StockMovement.product_variant_id == variant_id,
            StockMovement.batch_id.is_not_distinct_from(batch_id),
        )
    )
    return Decimal(value or 0)


def reserved(
    session: Session,
    facility_id: uuid.UUID,
    variant_id: uuid.UUID,
    batch_id: uuid.UUID | None,
    *,
    excluding: set[uuid.UUID] | None = None,
) -> Decimal:
    query = select(func.coalesce(func.sum(StockReservation.reserved_qty), 0)).where(
        StockReservation.facility_id == facility_id,
        StockReservation.product_variant_id == variant_id,
        StockReservation.batch_id.is_not_distinct_from(batch_id),
        StockReservation.status == "active",
    )
    if excluding:
        query = query.where(StockReservation.id.not_in(excluding))
    return Decimal(session.scalar(query) or 0)


def free(
    session: Session, facility_id: uuid.UUID, variant_id: uuid.UUID, batch_id: uuid.UUID | None
) -> Decimal:
    return on_hand(session, facility_id, variant_id, batch_id) - reserved(
        session, facility_id, variant_id, batch_id
    )


def insufficient(
    needed: Decimal, have: Decimal, unit: str, sku: str, batch: Batch | None
) -> ApiError:
    where = f" in batch {batch.batch_number}" if batch else ""
    return conflict(
        f"Not enough stock of {sku}{where}: {have.normalize():f} {unit} available, "
        f"{needed.normalize():f} needed.",
        "INSUFFICIENT_STOCK",
        details={"available": f"{have.normalize():f}", "needed": f"{needed.normalize():f}"},
    )


@dataclass(frozen=True)
class Balance:
    facility_id: uuid.UUID
    variant_id: uuid.UUID
    batch_id: uuid.UUID | None
    on_hand: Decimal
    reserved: Decimal


def balances(session: Session, where: list[ColumnElement[bool]]) -> list[Balance]:
    """Non-zero balances (or reservations) per facility, variant and batch."""
    moves = (
        select(
            StockMovement.facility_id.label("facility_id"),
            StockMovement.product_variant_id.label("variant_id"),
            StockMovement.batch_id.label("batch_id"),
            func.sum(_SIGNED).label("on_hand"),
        )
        .where(StockMovement.product_variant_id.is_not(None), *where)
        .group_by(
            StockMovement.facility_id, StockMovement.product_variant_id, StockMovement.batch_id
        )
    )
    totals: dict[tuple[Any, Any, Any], list[Decimal]] = {}
    for row in session.execute(moves):
        totals[(row.facility_id, row.variant_id, row.batch_id)] = [Decimal(row.on_hand), ZERO]
    # Reservations only exist where stock was available, so every key is already present.
    reservations = (
        select(
            StockReservation.facility_id,
            StockReservation.product_variant_id,
            StockReservation.batch_id,
            func.sum(StockReservation.reserved_qty),
        )
        .where(StockReservation.status == "active")
        .group_by(
            StockReservation.facility_id,
            StockReservation.product_variant_id,
            StockReservation.batch_id,
        )
    )
    for facility_id, variant_id, batch_id, amount in session.execute(reservations):
        key = (facility_id, variant_id, batch_id)
        if key in totals:
            totals[key][1] = Decimal(amount)
    return [
        Balance(f, v, b, values[0], values[1])
        for (f, v, b), values in totals.items()
        if values[0] != 0 or values[1] != 0
    ]


# --- posting -------------------------------------------------------------------------------
def post(
    session: Session,
    principal: Principal,
    *,
    facility_id: uuid.UUID,
    variant: ProductVariant,
    batch_id: uuid.UUID | None,
    movement_type: str,
    direction: str,
    quantity: Decimal,
    reference_type: str,
    reference_id: uuid.UUID | None,
    notes: str | None = None,
) -> StockMovement:
    movement = StockMovement(
        facility_id=facility_id,
        product_id=variant.product_id,
        product_variant_id=variant.id,
        batch_id=batch_id,
        movement_type=movement_type,
        direction=direction,
        quantity=quantity,
        unit=variant.sales_unit,
        reference_type=reference_type,
        reference_id=reference_id,
        created_by=principal.employee_id,
        notes=notes,
    )
    session.add(movement)
    session.flush()
    audit.record(
        session,
        entity="inventory.stock_movements",
        action="insert",
        record_id=movement.id,
        actor_employee_id=principal.employee_id,
        new={
            "facility_id": facility_id,
            "product_variant_id": variant.id,
            "batch_id": batch_id,
            "movement_type": movement_type,
            "direction": direction,
            "quantity": quantity,
            "reference_type": reference_type,
            "reference_id": reference_id,
        },
        reason=notes,
    )
    return movement
