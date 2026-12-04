"""ORM mappings for farms, farmer cases and recommendations.

DDL lives in migrations (0001 baseline, 0002 row_version, 0010 agronomy).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from gbo_api.shared.database import Base


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


class Farm(Base):
    __tablename__ = "farms"
    __table_args__ = {"schema": "agronomy"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.organisations.id"))
    farm_name: Mapped[str | None] = mapped_column(Text)
    area: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    area_uom: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 7))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 7))
    primary_crop: Mapped[str | None] = mapped_column(Text)
    variety: Mapped[str | None] = mapped_column(Text)
    irrigation_source: Mapped[str | None] = mapped_column(Text)
    location_text: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": row_version, "eager_defaults": True}  # noqa: RUF012


class FarmerCase(Base):
    __tablename__ = "farmer_cases"
    __table_args__ = {"schema": "agronomy"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    case_number: Mapped[str] = mapped_column(Text)
    organisation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.organisations.id"))
    farm_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agronomy.farms.id"))
    assigned_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    crop: Mapped[str] = mapped_column(Text)
    variety: Mapped[str | None] = mapped_column(Text)
    plant_age_years: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    growth_stage: Mapped[str | None] = mapped_column(Text)
    problem_description: Mapped[str] = mapped_column(Text)
    symptoms: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    severity: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="open")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": row_version, "eager_defaults": True}  # noqa: RUF012


class Recommendation(Base):
    __tablename__ = "case_recommendations"
    __table_args__ = {"schema": "agronomy"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    farmer_case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agronomy.farmer_cases.id"))
    recommendation_text: Mapped[str] = mapped_column(Text)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    safety_notes: Mapped[str | None] = mapped_column(Text)
    source_references: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    ai_generated: Mapped[bool] = mapped_column(Boolean, default=False)
    recommended_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    recommended_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    review_status: Mapped[str] = mapped_column(Text, default="pending_review")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)
    follow_up_date: Mapped[date | None] = mapped_column(Date)
    outcome: Mapped[str | None] = mapped_column(Text)
    outcome_notes: Mapped[str | None] = mapped_column(Text)
    outcome_recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    outcome_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _updated_at()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": row_version, "eager_defaults": True}  # noqa: RUF012
