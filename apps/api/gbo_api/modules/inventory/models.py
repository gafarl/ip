"""ORM mappings for facilities, batches, the stock ledger, reservations and adjustments.

DDL lives in migrations (0001 baseline, 0002 corrections, 0006 inventory and dispatch).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    Integer,
    Numeric,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from gbo_api.shared.database import Base


def _versioned(column: Any) -> dict[str, Any]:
    return {"version_id_col": column, "eager_defaults": True}


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


class Facility(Base):
    __tablename__ = "facilities"
    __table_args__ = {"schema": "inventory"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    facility_code: Mapped[str] = mapped_column(Text)
    facility_name: Mapped[str] = mapped_column(Text)
    facility_type: Mapped[str] = mapped_column(Text)
    address_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.addresses.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = {"schema": "inventory"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    batch_number: Mapped[str] = mapped_column(Text)
    manufacturing_facility_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory.facilities.id")
    )
    manufactured_on: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date)
    quality_status: Mapped[str] = mapped_column(Text, default="pending")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    quality_decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    quality_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quality_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class StockMovement(Base):
    """Append-only: rows are inserted, never updated or deleted (trigger-enforced)."""

    __tablename__ = "stock_movements"
    __table_args__ = {"schema": "inventory"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    facility_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.facilities.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    product_variant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.product_variants.id")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    movement_type: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit: Mapped[str | None] = mapped_column(Text)
    reference_type: Mapped[str | None] = mapped_column(Text)
    reference_id: Mapped[uuid.UUID | None] = mapped_column()
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    notes: Mapped[str | None] = mapped_column(Text)


class StockReservation(Base):
    __tablename__ = "stock_reservations"
    __table_args__ = {"schema": "inventory"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales.order_items.id"))
    facility_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.facilities.id"))
    product_variant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.product_variants.id")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    dispatch_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("logistics.dispatch_items.id")
    )
    reserved_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    status: Mapped[str] = mapped_column(Text, default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class StockAdjustment(Base):
    __tablename__ = "stock_adjustments"
    __table_args__ = {"schema": "inventory"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    adjustment_number: Mapped[str] = mapped_column(Text)
    facility_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.facilities.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.product_variants.id")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    direction: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.employees.id"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    movement_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("inventory.stock_movements.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)
