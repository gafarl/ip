"""ORM mappings for BOMs, production orders, material issues and QC tests.

DDL lives in migrations (0001 baseline, 0009 manufacturing).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, FetchedValue, ForeignKey, Integer, Numeric, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from gbo_api.shared.database import Base


def _versioned(column: Any) -> dict[str, Any]:
    return {"version_id_col": column, "eager_defaults": True}


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


class Bom(Base):
    __tablename__ = "boms"
    __table_args__ = {"schema": "manufacturing"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    output_variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.product_variants.id"))
    version: Mapped[str] = mapped_column(Text)
    output_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    output_uom: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="draft")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    items: Mapped[list[BomItem]] = relationship(
        order_by="BomItem.line_no", cascade="all, delete-orphan", lazy="selectin"
    )

    __mapper_args__ = _versioned(row_version)


class BomItem(Base):
    __tablename__ = "bom_items"
    __table_args__ = {"schema": "manufacturing"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    bom_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("manufacturing.boms.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    input_product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    input_variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.product_variants.id"))
    input_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    input_uom: Mapped[str] = mapped_column(Text)


class ProductionOrder(Base):
    __tablename__ = "production_orders"
    __table_args__ = {"schema": "manufacturing"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    production_number: Mapped[str] = mapped_column(Text)
    facility_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.facilities.id"))
    bom_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("manufacturing.boms.id"))
    output_product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.products.id"))
    output_variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.product_variants.id"))
    output_batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    planned_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    actual_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    status: Mapped[str] = mapped_column(Text, default="planned")
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    released_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class MaterialIssue(Base):
    __tablename__ = "production_material_issues"
    __table_args__ = {"schema": "manufacturing"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    production_order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manufacturing.production_orders.id")
    )
    bom_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("manufacturing.bom_items.id"))
    input_variant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.product_variants.id"))
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    movement_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.stock_movements.id"))
    issued_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    notes: Mapped[str | None] = mapped_column(Text)


class QcTest(Base):
    """Append-only in practice: corrections are new tests (the latest per parameter counts)."""

    __tablename__ = "qc_tests"
    __table_args__ = {"schema": "manufacturing"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.batches.id"))
    production_order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("manufacturing.production_orders.id")
    )
    parameter: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(Text)
    spec_min: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    spec_max: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    result_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    result_text: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    tested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.employees.id"))
    tested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    note: Mapped[str | None] = mapped_column(Text)
