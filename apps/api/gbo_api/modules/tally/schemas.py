"""Request/response models for the TallyPrime integration (phase 5).

Spec names are kept for the connector protocol (ConnectorHeartbeat, ConnectorStatus,
ConnectorJobEnvelope, ConnectorJob, ConnectorJobResult) and for sync runs (TallySyncRequest,
SyncRun). Additions are listed in docs/api/openapi-changes.md.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.tally.records import Amount, RecordType
from gbo_api.shared.pagination import PageMeta

Text120 = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
Text200 = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
Note = Annotated[str, StringConstraints(min_length=1, max_length=1000, strip_whitespace=True)]
SyncStatus = Literal["queued", "running", "succeeded", "partial", "failed", "cancelled"]
SyncType = Literal["export_tally_data", "test_connection"]
SyncMode = Literal["incremental", "full_reconciliation"]
MappingStatus = Literal["unmapped", "suggested", "confirmed", "ignored"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- connector protocol (machine credential) --------------------------------------------------
class ConnectorHeartbeat(_Strict):
    connector_id: str = Field(max_length=100)
    version: str = Field(min_length=1, max_length=40)
    status: Literal["online", "degraded"]
    tally_company_names: list[Text200] = Field(default_factory=list, max_length=50)
    observed_at: datetime
    diagnostics: dict[str, Any] | None = None


class ConnectorStatus(BaseModel):
    accepted: bool
    server_time: datetime
    next_poll_after_seconds: int


class ConnectorJob(BaseModel):
    id: uuid.UUID
    job_type: SyncType
    payload: dict[str, Any]


class ConnectorJobEnvelope(BaseModel):
    job: ConnectorJob | None = None


class BatchUpload(_Strict):
    batch_no: int = Field(ge=1, le=10000)
    schema_version: Literal["gbo.tally.v1"]
    record_type: RecordType
    # Records are validated one by one at import so a bad record becomes a sync error
    # instead of rejecting the whole batch.
    records: list[dict[str, Any]] = Field(max_length=2000)


class BatchReceipt(BaseModel):
    batch_no: int
    record_type: str
    record_count: int
    sha256: str
    received_at: datetime
    duplicate: bool = False


class JobError(_Strict):
    record_type: RecordType | None = None
    external_record_key: Text200 | None = None
    error_code: str = Field(min_length=1, max_length=60)
    message: str = Field(min_length=1, max_length=1000)


class ControlTotal(_Strict):
    record_type: RecordType
    count: int = Field(ge=0)
    amount: Amount | None = None


class ConnectorJobResult(_Strict):
    status: Literal["succeeded", "partial", "failed"]
    completed_at: datetime
    records_read: int = Field(default=0, ge=0)
    records_imported: int = Field(default=0, ge=0)
    records_rejected: int = Field(default=0, ge=0)
    result_reference: str | None = Field(default=None, max_length=200)
    errors: list[JobError] = Field(default_factory=list, max_length=500)
    # Proposed: what the connector read from Tally, per record type, so the server can check
    # that what it imported adds up (reconciliation).
    control_totals: list[ControlTotal] = Field(default_factory=list, max_length=10)


class Accepted(BaseModel):
    accepted: bool = True


# --- connectors and companies (employees) -----------------------------------------------------
class ConnectorCreate(_Strict):
    connector_name: Text120


class ConnectorOut(BaseModel):
    id: uuid.UUID
    connector_name: str
    status: Literal["active", "revoked"]
    health: Literal["online", "degraded", "stale", "never_seen", "revoked"]
    last_heartbeat_at: datetime | None = None
    last_version: str | None = None
    reported_companies: list[str]
    previous_credential_valid_until: datetime | None = None
    created_at: datetime
    created_by: EmployeeRef | None = None
    rotated_at: datetime | None = None
    revoked_at: datetime | None = None
    revoke_reason: str | None = None
    version: int


class ConnectorList(BaseModel):
    items: list[ConnectorOut]


class ConnectorCredential(BaseModel):
    """Returned once, when the credential is created or rotated. It is never stored."""

    connector: ConnectorOut
    credential: str
    notice: str


class CompanyCreate(_Strict):
    connector_id: uuid.UUID
    tally_company_name: Text200
    tally_company_guid: Text120 | None = None
    financial_year_start: date | None = None
    financial_year_end: date | None = None
    is_primary: bool = False
    allowed_scopes: list[RecordType] | None = None


class CompanyPatch(_Strict):
    connector_id: uuid.UUID | None = None
    tally_company_guid: Text120 | None = None
    financial_year_start: date | None = None
    financial_year_end: date | None = None
    is_primary: bool | None = None
    is_active: bool | None = None
    allowed_scopes: list[RecordType] | None = None

    @model_validator(mode="after")
    def _some(self) -> CompanyPatch:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class CompanyOut(BaseModel):
    id: uuid.UUID
    tally_company_name: str
    tally_company_guid: str | None = None
    connector_id: uuid.UUID | None = None
    connector_name: str | None = None
    financial_year_start: date | None = None
    financial_year_end: date | None = None
    is_primary: bool
    is_active: bool
    allowed_scopes: list[str]
    last_successful_sync_at: datetime | None = None
    version: int


class CompanyList(BaseModel):
    items: list[CompanyOut]


# --- sync runs ----------------------------------------------------------------------------
class TallySyncRequest(_Strict):
    tally_company_id: uuid.UUID
    sync_type: SyncType = "export_tally_data"
    data_scope: list[str] = Field(default_factory=list, max_length=6)
    from_date: date | None = None
    to_date: date | None = None
    mode: SyncMode = "incremental"

    @model_validator(mode="after")
    def _dates(self) -> TallySyncRequest:
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError("from_date must not be after to_date.")
        return self


class ReconciliationOut(BaseModel):
    record_type: str
    expected_count: int | None = None
    actual_count: int
    expected_amount: str | None = None
    actual_amount: str | None = None
    status: Literal["matched", "mismatch", "not_checked"]


class BatchSummary(BaseModel):
    batch_no: int
    record_type: str | None = None
    record_count: int
    received_at: datetime
    purged: bool


class SyncRun(BaseModel):
    id: uuid.UUID
    tally_company_id: uuid.UUID
    tally_company_name: str
    sync_type: SyncType
    status: SyncStatus
    data_scope: list[str]
    mode: SyncMode
    from_date: date | None = None
    to_date: date | None = None
    requested_at: datetime
    requested_by: EmployeeRef | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    records_read: int
    records_created: int
    records_updated: int
    records_rejected: int
    error_count: int
    open_error_count: int
    error_summary: str | None = None
    job_status: str | None = None
    reconciliation: list[ReconciliationOut] | None = None
    batches: list[BatchSummary] | None = None


class SyncRunPage(BaseModel):
    items: list[SyncRun]
    meta: PageMeta


class SyncErrorOut(BaseModel):
    id: uuid.UUID
    sync_run_id: uuid.UUID
    record_type: str | None = None
    external_record_key: str | None = None
    error_code: str | None = None
    error_message: str
    severity: Literal["error", "warning"]
    occurred_at: datetime
    resolved_at: datetime | None = None
    resolved_by: EmployeeRef | None = None
    resolution_note: str | None = None


class SyncErrorPage(BaseModel):
    items: list[SyncErrorOut]
    meta: PageMeta


class ResolveIn(_Strict):
    note: Note


# --- ledger mapping --------------------------------------------------------------------------
class OrganisationRef(BaseModel):
    id: uuid.UUID
    name: str
    gstin: str | None = None


class LedgerMapOut(BaseModel):
    id: uuid.UUID
    tally_company_id: uuid.UUID
    tally_guid: str | None = None
    tally_ledger_name: str
    parent_group: str | None = None
    gstin: str | None = None
    mapping_status: MappingStatus
    organisation: OrganisationRef | None = None
    suggested_organisation: OrganisationRef | None = None
    suggestion_reason: str | None = None
    mapped_by: EmployeeRef | None = None
    mapped_at: datetime | None = None
    last_synced_at: datetime | None = None
    version: int


class LedgerMapPage(BaseModel):
    items: list[LedgerMapOut]
    meta: PageMeta


class LedgerConfirm(_Strict):
    organisation_id: uuid.UUID


class LedgerUnmap(_Strict):
    reason: Note
    ignore: bool = False


# --- imported data -------------------------------------------------------------------------
class TallyMoney(BaseModel):
    amount: str
    currency: str


class InvoiceOut(BaseModel):
    id: uuid.UUID
    tally_company_id: uuid.UUID
    tally_guid: str
    voucher_type: str
    invoice_number: str
    invoice_date: date
    financial_year: str
    due_date: date | None = None
    party_ledger_name: str
    organisation: OrganisationRef | None = None
    amount: TallyMoney
    reference: str | None = None
    is_cancelled: bool
    snapshot_at: datetime
    source_run_id: uuid.UUID


class InvoicePage(BaseModel):
    items: list[InvoiceOut]
    meta: PageMeta


class AllocationOut(BaseModel):
    bill_reference: str
    amount: TallyMoney


class ReceiptOut(BaseModel):
    id: uuid.UUID
    tally_company_id: uuid.UUID
    tally_guid: str
    voucher_type: str
    voucher_number: str
    voucher_date: date
    financial_year: str
    party_ledger_name: str
    organisation: OrganisationRef | None = None
    amount: TallyMoney
    allocations: list[AllocationOut]
    is_cancelled: bool
    snapshot_at: datetime


class ReceiptPage(BaseModel):
    items: list[ReceiptOut]
    meta: PageMeta


class CreditNoteOut(BaseModel):
    id: uuid.UUID
    tally_company_id: uuid.UUID
    tally_guid: str
    voucher_type: str
    voucher_number: str
    voucher_date: date
    financial_year: str
    party_ledger_name: str
    organisation: OrganisationRef | None = None
    amount: TallyMoney
    against_bill_reference: str | None = None
    reference: str | None = None
    is_cancelled: bool
    snapshot_at: datetime


class CreditNotePage(BaseModel):
    items: list[CreditNoteOut]
    meta: PageMeta


class OutstandingOut(BaseModel):
    party_ledger_name: str
    organisation: OrganisationRef | None = None
    bill_reference: str
    bill_date: date | None = None
    due_date: date | None = None
    days_overdue: int | None = None
    original_amount: TallyMoney | None = None
    pending_amount: TallyMoney


class OutstandingPage(BaseModel):
    as_of_date: date | None = None
    sync_run_id: uuid.UUID | None = None
    total_pending: TallyMoney
    provisional: bool = True
    items: list[OutstandingOut]
    meta: PageMeta


DispatchMatch = Literal[
    "matched", "no_invoice_reference", "not_in_tally", "cancelled_in_tally", "customer_mismatch"
]


class DispatchInvoiceRow(BaseModel):
    dispatch_id: uuid.UUID
    dispatch_number: str
    dispatched_at: datetime | None = None
    order_number: str
    customer: OrganisationRef
    invoice_reference: str | None = None
    match: DispatchMatch
    invoice: InvoiceOut | None = None


class DispatchInvoicePage(BaseModel):
    provisional: bool = True
    counts: dict[str, int]
    items: list[DispatchInvoiceRow]
    meta: PageMeta
