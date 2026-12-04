"""ORM mappings for core customer master and CRM tables. DDL lives in migrations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    Boolean,
    DateTime,
    FetchedValue,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from gbo_api.shared.database import Base

_VERSIONED = {"eager_defaults": True}


def _versioned(column: Any) -> dict[str, Any]:
    return {"version_id_col": column, **_VERSIONED}


class Territory(Base):
    __tablename__ = "territories"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.territories.id"))
    name: Mapped[str] = mapped_column(Text)
    territory_type: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(String(2))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class Organisation(Base):
    __tablename__ = "organisations"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organisation_code: Mapped[str | None] = mapped_column(Text)
    legal_name: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    name_normalised: Mapped[str | None] = mapped_column(Text)
    organisation_type: Mapped[str] = mapped_column(Text)
    gstin: Mapped[str | None] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(String(2), server_default="IN")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    phone: Mapped[str | None] = mapped_column(Text)
    phone_normalised: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    email_normalised: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    account_owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    roles: Mapped[list[OrganisationRole]] = relationship(
        cascade="all, delete-orphan", order_by="OrganisationRole.role_code"
    )
    territories: Mapped[list[OrganisationTerritory]] = relationship(cascade="all, delete-orphan")

    __mapper_args__ = _versioned(row_version)

    @property
    def sales_territory_id(self) -> uuid.UUID | None:
        return next(
            (t.territory_id for t in self.territories if t.assignment_type == "sales"), None
        )


class OrganisationRole(Base):
    __tablename__ = "organisation_roles"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    organisation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.organisations.id"), primary_key=True
    )
    role_code: Mapped[str] = mapped_column(Text, primary_key=True)


class OrganisationTerritory(Base):
    __tablename__ = "organisation_territories"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    organisation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.organisations.id"), primary_key=True
    )
    territory_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.territories.id"), primary_key=True
    )
    assignment_type: Mapped[str] = mapped_column(Text, primary_key=True, default="sales")


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.organisations.id"))
    full_name: Mapped[str] = mapped_column(Text)
    designation: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    phone_normalised: Mapped[str | None] = mapped_column(Text)
    whatsapp_phone: Mapped[str | None] = mapped_column(Text)
    whatsapp_normalised: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    email_normalised: Mapped[str | None] = mapped_column(Text)
    preferred_language: Mapped[str | None] = mapped_column(Text)
    whatsapp_opt_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    whatsapp_opt_in_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    whatsapp_opt_in_source: Mapped[str | None] = mapped_column(Text)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class Address(Base):
    __tablename__ = "addresses"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.organisations.id"))
    address_type: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    line1: Mapped[str] = mapped_column(Text)
    line2: Mapped[str | None] = mapped_column(Text)
    village_city: Mapped[str | None] = mapped_column(Text)
    district: Mapped[str | None] = mapped_column(Text)
    state_region: Mapped[str | None] = mapped_column(Text)
    postal_code: Mapped[str | None] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(String(2), server_default="IN")
    gst_state_code: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Numeric(10, 7))
    longitude: Mapped[float | None] = mapped_column(Numeric(10, 7))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class LeadSource(Base):
    __tablename__ = "lead_sources"
    __table_args__ = {"schema": "crm"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Lead(Base):
    __tablename__ = "leads"
    __table_args__ = {"schema": "crm"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lead_number: Mapped[str] = mapped_column(Text)
    organisation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.organisations.id"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.contacts.id"))
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crm.lead_sources.id"))
    source_detail: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    territory_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.territories.id"))
    interested_products: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(Text, default="new")
    qualification_notes: Mapped[str | None] = mapped_column(Text)
    converted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    contact_name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    phone_normalised: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    email_normalised: Mapped[str | None] = mapped_column(Text)
    organisation_name: Mapped[str | None] = mapped_column(Text)
    organisation_name_normalised: Mapped[str | None] = mapped_column(Text)
    organisation_type: Mapped[str | None] = mapped_column(Text)
    gstin: Mapped[str | None] = mapped_column(Text)
    campaign: Mapped[str | None] = mapped_column(Text)
    crop_interest: Mapped[list[str]] = mapped_column(JSONB, default=list)
    priority: Mapped[str] = mapped_column(Text, default="normal")
    next_follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    lost_reason: Mapped[str | None] = mapped_column(Text)
    duplicate_status: Mapped[str] = mapped_column(Text, default="new_record")
    matched_organisation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.organisations.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    source: Mapped[LeadSource | None] = relationship(lazy="joined")
    matches: Mapped[list[DuplicateMatch]] = relationship(
        foreign_keys="DuplicateMatch.lead_id", order_by="DuplicateMatch.created_at"
    )

    __mapper_args__ = _versioned(row_version)


class Activity(Base):
    __tablename__ = "activities"
    __table_args__ = {"schema": "crm"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.organisations.id"))
    lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crm.leads.id"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.contacts.id"))
    owner_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    activity_type: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class DuplicateMatch(Base):
    __tablename__ = "lead_duplicate_matches"
    __table_args__ = {"schema": "crm"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("crm.leads.id"))
    matched_organisation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.organisations.id")
    )
    matched_lead_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("crm.leads.id"))
    match_reasons: Mapped[list[str]] = mapped_column(ARRAY(Text))
    status: Mapped[str] = mapped_column(Text, default="pending")
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)
