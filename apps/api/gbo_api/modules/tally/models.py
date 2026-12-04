"""ORM mappings for the TallyPrime integration (migration 0008)."""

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
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from gbo_api.shared.database import Base

_INTEGRATION = {"schema": "integration"}
_FINANCE = {"schema": "finance"}


def _versioned(column: Any) -> dict[str, Any]:
    return {"version_id_col": column, "eager_defaults": True}


class ExternalSystem(Base):
    __tablename__ = "external_systems"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    system_code: Mapped[str] = mapped_column(Text)
    system_name: Mapped[str] = mapped_column(Text)
    system_type: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class TallyConnector(Base):
    __tablename__ = "tally_connectors"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    connector_name: Mapped[str] = mapped_column(Text)
    credential_hash: Mapped[str] = mapped_column(Text)
    previous_credential_hash: Mapped[str | None] = mapped_column(Text)
    previous_valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="active")
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(Text)
    last_version: Mapped[str | None] = mapped_column(Text)
    reported_companies: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    diagnostics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    rotated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )

    __mapper_args__ = _versioned(row_version)


class TallyCompany(Base):
    __tablename__ = "tally_companies"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    external_system_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.external_systems.id")
    )
    connector_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("integration.tally_connectors.id")
    )
    tally_company_name: Mapped[str] = mapped_column(Text)
    tally_company_guid: Mapped[str | None] = mapped_column(Text)
    financial_year_start: Mapped[date | None] = mapped_column(Date)
    financial_year_end: Mapped[date | None] = mapped_column(Date)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    allowed_scopes: Mapped[list[str]] = mapped_column(ARRAY(Text))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )

    __mapper_args__ = _versioned(row_version)


class SyncRun(Base):
    __tablename__ = "tally_sync_runs"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tally_company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.tally_companies.id")
    )
    sync_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="queued")
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    data_scope: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    mode: Mapped[str] = mapped_column(Text, default="incremental")
    from_date: Mapped[date | None] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    records_read: Mapped[int] = mapped_column(Integer, default=0)
    records_created: Mapped[int] = mapped_column(Integer, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text)


class ConnectorJob(Base):
    __tablename__ = "tally_connector_jobs"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    connector_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_connectors.id"))
    sync_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    tally_company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.tally_companies.id")
    )
    job_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    leased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayloadBatch(Base):
    __tablename__ = "tally_payload_batches"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_connector_jobs.id"))
    sync_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    batch_no: Mapped[int] = mapped_column(Integer)
    schema_version: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    record_count: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SyncError(Base):
    __tablename__ = "tally_sync_errors"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sync_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    record_type: Mapped[str | None] = mapped_column(Text)
    external_record_key: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, default="error")
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    resolution_note: Mapped[str | None] = mapped_column(Text)


class ReconciliationResult(Base):
    __tablename__ = "tally_reconciliation_results"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    sync_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    record_type: Mapped[str] = mapped_column(Text)
    expected_count: Mapped[int | None] = mapped_column(Integer)
    actual_count: Mapped[int] = mapped_column(Integer)
    expected_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    actual_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerMap(Base):
    __tablename__ = "tally_ledger_maps"
    __table_args__ = _INTEGRATION

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tally_company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.tally_companies.id")
    )
    tally_guid: Mapped[str | None] = mapped_column(Text)
    tally_ledger_name: Mapped[str] = mapped_column(Text)
    tally_master_id: Mapped[str | None] = mapped_column(Text)
    parent_group: Mapped[str | None] = mapped_column(Text)
    gstin: Mapped[str | None] = mapped_column(Text)
    mapping_status: Mapped[str] = mapped_column(Text, default="unmapped")
    organisation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.organisations.id"))
    suggested_organisation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.organisations.id")
    )
    suggestion_reason: Mapped[str | None] = mapped_column(Text)
    mapped_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    mapped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), server_onupdate=FetchedValue()
    )

    __mapper_args__ = _versioned(row_version)


class _VoucherSnapshot:
    """Columns shared by the versioned voucher snapshots (one current row per Tally GUID)."""

    tally_company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.tally_companies.id")
    )
    tally_guid: Mapped[str] = mapped_column(Text)
    voucher_type: Mapped[str] = mapped_column(Text)
    financial_year: Mapped[str] = mapped_column(Text)
    party_ledger_guid: Mapped[str | None] = mapped_column(Text)
    party_ledger_name: Mapped[str] = mapped_column(Text)
    organisation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.organisations.id"))
    currency_code: Mapped[str] = mapped_column(String(3), default="INR")
    is_cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    content_hash: Mapped[str] = mapped_column(Text)
    source_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    snapshot_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InvoiceSnapshot(_VoucherSnapshot, Base):
    __tablename__ = "invoice_snapshots"
    __table_args__ = _FINANCE

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_number: Mapped[str] = mapped_column(Text)
    invoice_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    invoice_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    outstanding_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    reference: Mapped[str | None] = mapped_column(Text)


class ReceiptSnapshot(_VoucherSnapshot, Base):
    __tablename__ = "receipt_snapshots"
    __table_args__ = _FINANCE

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    voucher_number: Mapped[str] = mapped_column(Text)
    voucher_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    reference_invoice_number: Mapped[str | None] = mapped_column(Text)


class ReceiptAllocation(Base):
    __tablename__ = "receipt_allocations"
    __table_args__ = _FINANCE

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    receipt_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("finance.receipt_snapshots.id")
    )
    bill_reference: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))


class CreditNoteSnapshot(_VoucherSnapshot, Base):
    __tablename__ = "credit_note_snapshots"
    __table_args__ = _FINANCE

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    voucher_number: Mapped[str] = mapped_column(Text)
    voucher_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    against_bill_reference: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)


class OutstandingSnapshot(Base):
    __tablename__ = "outstanding_snapshots"
    __table_args__ = _FINANCE

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tally_company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("integration.tally_companies.id")
    )
    sync_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration.tally_sync_runs.id"))
    as_of_date: Mapped[date] = mapped_column(Date)
    party_ledger_guid: Mapped[str] = mapped_column(Text)
    party_ledger_name: Mapped[str] = mapped_column(Text)
    organisation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.organisations.id"))
    bill_reference: Mapped[str] = mapped_column(Text)
    bill_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    original_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    pending_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency_code: Mapped[str] = mapped_column(String(3), default="INR")
