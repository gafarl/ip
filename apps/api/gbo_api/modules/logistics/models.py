"""ORM mappings for dispatches (phase 4a) and shipments, delivery and claims (phase 4b)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, DateTime, FetchedValue, ForeignKey, Integer, Numeric, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from gbo_api.shared.database import Base


def _versioned(column: Any) -> dict[str, Any]:
    return {"version_id_col": column, "eager_defaults": True}


class Dispatch(Base):
    __tablename__ = "dispatches"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dispatch_number: Mapped[str] = mapped_column(Text)
    sales_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales.sales_orders.id"))
    facility_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory.facilities.id"))
    dispatch_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="planned")
    invoice_reference: Mapped[str | None] = mapped_column(Text)
    eway_bill_number: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatched_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    items: Mapped[list[DispatchItem]] = relationship(
        order_by="DispatchItem.line_no", cascade="all, delete-orphan"
    )

    __mapper_args__ = _versioned(row_version)


class DispatchItem(Base):
    __tablename__ = "dispatch_items"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dispatch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.dispatches.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    order_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sales.order_items.id"))
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.product_variants.id")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    quantity_packed: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit: Mapped[str | None] = mapped_column(Text)
    package_count: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    gross_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))


class DispatchStatusChange(Base):
    __tablename__ = "dispatch_status_history"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dispatch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.dispatches.id"))
    old_status: Mapped[str | None] = mapped_column(Text)
    new_status: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str | None] = mapped_column(Text)


def _touched() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_number: Mapped[str] = mapped_column(Text)
    dispatch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.dispatches.id"))
    # FK to logistics.transporters in the database; that master is not mapped yet.
    transporter_id: Mapped[uuid.UUID | None] = mapped_column()
    destination_address_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.addresses.id")
    )
    transport_mode: Mapped[str] = mapped_column(Text, default="road")
    transporter_name: Mapped[str | None] = mapped_column(Text)
    vehicle_number: Mapped[str | None] = mapped_column(Text)
    driver_phone: Mapped[str | None] = mapped_column(Text)
    lr_gr_number: Mapped[str | None] = mapped_column(Text)
    tracking_reference: Mapped[str | None] = mapped_column(Text)
    tracking_method: Mapped[str] = mapped_column(Text, default="manual")
    notes: Mapped[str | None] = mapped_column(Text)
    dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="dispatched")
    confirmation_status: Mapped[str] = mapped_column(Text, default="not_requested")
    pod_status: Mapped[str] = mapped_column(Text, default="missing")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    close_note: Mapped[str | None] = mapped_column(Text)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _touched()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    items: Mapped[list[ShipmentItem]] = relationship(
        order_by="ShipmentItem.line_no", cascade="all, delete-orphan"
    )

    __mapper_args__ = _versioned(row_version)


class ShipmentItem(Base):
    __tablename__ = "shipment_items"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    dispatch_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.dispatch_items.id"))
    product_variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.product_variants.id")
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inventory.batches.id"))
    quantity_dispatched: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit: Mapped[str | None] = mapped_column(Text)
    quantity_customer_confirmed: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    quantity_damaged: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal(0))
    quantity_short: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal(0))


class TrackingEvent(Base):
    __tablename__ = "tracking_events"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    event_type: Mapped[str] = mapped_column(Text)
    location_text: Mapped[str | None] = mapped_column(Text)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reported_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    source: Mapped[str] = mapped_column(Text, default="manual")
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LogisticsIssue(Base):
    __tablename__ = "logistics_issues"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    issue_type: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, default="medium")
    description: Mapped[str] = mapped_column(Text)
    affected_items: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    owner_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    reported_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    status: Mapped[str] = mapped_column(Text, default="open")
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _touched()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class ConfirmationToken(Base):
    __tablename__ = "customer_confirmation_tokens"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.contacts.id"))
    token_hash: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(Text, default="whatsapp")
    language: Mapped[str] = mapped_column(Text, default="en")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeliveryConfirmation(Base):
    __tablename__ = "delivery_confirmations"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    confirmation_channel: Mapped[str] = mapped_column(Text)
    receipt_status: Mapped[str] = mapped_column(Text)
    customer_contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.contacts.id"))
    confirmer_name: Mapped[str] = mapped_column(Text)
    confirmer_phone: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    condition: Mapped[str | None] = mapped_column(Text)
    customer_remarks: Mapped[str | None] = mapped_column(Text)
    verification_method: Mapped[str] = mapped_column(Text)
    token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("logistics.customer_confirmation_tokens.id")
    )
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    items: Mapped[list[DeliveryConfirmationItem]] = relationship(cascade="all, delete-orphan")


class DeliveryConfirmationItem(Base):
    __tablename__ = "delivery_confirmation_items"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    confirmation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("logistics.delivery_confirmations.id")
    )
    shipment_item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipment_items.id"))
    quantity_received: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    quantity_damaged: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    quantity_short: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    condition_notes: Mapped[str | None] = mapped_column(Text)


class PodDocument(Base):
    __tablename__ = "pod_documents"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.file_objects.id"))
    document_type: Mapped[str] = mapped_column(Text)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    verification_status: Mapped[str] = mapped_column(Text, default="pending")
    verified_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = _touched()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class DeliveryClaim(Base):
    __tablename__ = "delivery_claims"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.shipments.id"))
    claim_number: Mapped[str] = mapped_column(Text)
    claim_type: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    claimed_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency_code: Mapped[str] = mapped_column(Text, default="INR")
    status: Mapped[str] = mapped_column(Text, default="open")
    item_details: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    confirmation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("logistics.delivery_confirmations.id")
    )
    owner_employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    raised_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    resolution_type: Mapped[str | None] = mapped_column(Text)
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    settlement_reference: Mapped[str | None] = mapped_column(Text)
    settled_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_note: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _touched()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)


class ClaimStatusChange(Base):
    __tablename__ = "claim_status_history"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    claim_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("logistics.delivery_claims.id"))
    old_status: Mapped[str | None] = mapped_column(Text)
    new_status: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    note: Mapped[str | None] = mapped_column(Text)


class ClaimEvidence(Base):
    __tablename__ = "claim_evidence"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("logistics.delivery_claims.id"), primary_key=True
    )
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.file_objects.id"), primary_key=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationEvent(Base):
    __tablename__ = "notification_events"
    __table_args__ = {"schema": "logistics"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("logistics.shipments.id"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.contacts.id"))
    channel: Mapped[str] = mapped_column(Text, default="whatsapp")
    template_code: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text, default="en")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confirmation_token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("logistics.customer_confirmation_tokens.id")
    )
    provider: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    send_status: Mapped[str] = mapped_column(Text, default="queued")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = _touched()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = _versioned(row_version)
