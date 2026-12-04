"""Request/response models for shipments, delivery confirmation, POD and claims (phase 4b).

Spec names are kept (ShipmentCreate, TrackingEventCreate, ConfirmationRequestCreate,
PublicConfirmationSubmit, PodCreate, ClaimCreate). Deviations are listed in
docs/api/openapi-changes.md; the main one: public confirmation lines are addressed by an
opaque per-link `line_ref` (1..n), never by internal ids (spec review 4.6 #1, S2).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.files.schemas import FileOut
from gbo_api.modules.sales.schemas import (
    Money,
    MoneyIn,
    Note,
    Quantity,
    Reason,
    _require_fields,
    _Strict,
)
from gbo_api.shared.pagination import PageMeta

Text60 = Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]
Text120 = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
Phone = Annotated[str, StringConstraints(min_length=6, max_length=20, pattern=r"^\+?[0-9 ()-]+$")]

TransportStatus = Literal[
    "dispatched",
    "in_transit",
    "delayed",
    "exception",
    "out_for_delivery",
    "delivered",
    "returned",
    "cancelled",
]
ConfirmationStatus = Literal[
    "not_requested", "requested", "confirmed", "discrepancy", "not_received"
]
PodStatus = Literal["missing", "pending", "verified", "rejected"]
EventType = Literal[
    "booked",
    "picked_up",
    "in_transit",
    "delayed",
    "reached_hub",
    "out_for_delivery",
    "delivered",
    "exception",
    "returned",
]
Attention = Literal[
    "overdue",
    "awaiting_confirmation",
    "discrepancy",
    "pod_missing",
    "pod_to_verify",
    "claim_open",
    "ready_to_close",
]


# --- shipments -----------------------------------------------------------------------------
class ShipmentCreate(_Strict):
    transporter_id: uuid.UUID | None = None
    transporter_name: Text120
    transport_mode: Literal["road", "rail", "air", "sea", "courier", "other"] = "road"
    vehicle_number: Text60 | None = None
    driver_phone: Phone | None = None
    lr_number: Text60 | None = None
    tracking_mode: Literal["manual", "carrier_api"]
    tracking_reference: Text60 | None = None
    dispatched_at: datetime | None = None
    expected_delivery_at: datetime | None = None
    notes: Note | None = None


class ShipmentPatch(_Strict):
    transporter_name: Text120 | None = None
    vehicle_number: Text60 | None = None
    driver_phone: Phone | None = None
    lr_number: Text60 | None = None
    tracking_reference: Text60 | None = None
    expected_delivery_at: datetime | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> ShipmentPatch:
        _require_fields(self, ("transporter_name",))
        return self


class TrackingEventCreate(_Strict):
    event_type: EventType
    event_time: datetime
    location_text: Annotated[str, StringConstraints(max_length=200)] | None = None
    notes: Note | None = None
    source: Literal["manual", "carrier_api"] = "manual"
    attachment_id: uuid.UUID | None = None


class TrackingEventOut(BaseModel):
    id: uuid.UUID
    event_type: str
    event_time: datetime
    location_text: str | None = None
    notes: str | None = None
    source: Literal["manual", "carrier_api"]
    recorded_by: uuid.UUID | None = None
    recorded_by_name: str | None = None
    recorded_at: datetime


class ShipmentLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    dispatch_item_id: uuid.UUID
    sku: str
    description: str | None = None
    batch_number: str | None = None
    dispatched: Quantity
    customer_received: Quantity | None = None
    damaged: Quantity | None = None
    short: Quantity | None = None


class LinkState(BaseModel):
    status: Literal["live", "used", "expired", "revoked"]
    expires_at: datetime
    created_at: datetime


class ShipmentOut(BaseModel):
    id: uuid.UUID
    shipment_number: str
    dispatch_id: uuid.UUID
    dispatch_number: str
    order_id: uuid.UUID
    order_number: str
    organisation_id: uuid.UUID
    organisation_name: str
    facility_name: str
    transporter_id: uuid.UUID | None = None
    transporter_name: str
    transport_mode: str
    vehicle_number: str | None = None
    driver_phone: str | None = None
    lr_number: str | None = None
    tracking_mode: Literal["manual", "carrier_api"]
    tracking_reference: str | None = None
    dispatched_at: datetime | None = None
    expected_delivery_at: datetime | None = None
    delivered_at: datetime | None = None
    notes: str | None = None
    status: TransportStatus
    confirmation_status: ConfirmationStatus
    pod_status: PodStatus
    open_claims: int
    attention: list[Attention]
    confirmation_link: LinkState | None = None
    items: list[ShipmentLineOut]
    tracking_events: list[TrackingEventOut]
    closed_at: datetime | None = None
    closed_by: EmployeeRef | None = None
    close_note: str | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    created_by: EmployeeRef | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class ShipmentPage(BaseModel):
    items: list[ShipmentOut]
    meta: PageMeta


class CloseIn(_Strict):
    note: Annotated[str, StringConstraints(max_length=1000, strip_whitespace=True)] | None = None


# --- issues --------------------------------------------------------------------------------
IssueType = Literal[
    "delay",
    "shortage",
    "damage",
    "wrong_goods",
    "address_problem",
    "transporter_problem",
    "freight_dispute",
    "other",
]
IssueStatus = Literal[
    "open", "investigating", "awaiting_customer", "waiting_external", "resolved", "closed"
]


class LogisticsIssueCreate(_Strict):
    issue_type: IssueType
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    description: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    affected_items: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=0)


class LogisticsIssuePatch(_Strict):
    status: IssueStatus | None = None
    severity: Literal["low", "medium", "high", "critical"] | None = None
    resolution_notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> LogisticsIssuePatch:
        _require_fields(self, ("status", "severity"))
        return self


class LogisticsIssueOut(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    issue_type: str
    severity: str
    description: str
    affected_items: list[dict[str, Any]]
    status: IssueStatus
    resolution_notes: str | None = None
    reported_by: EmployeeRef | None = None
    reported_at: datetime
    resolved_at: datetime | None = None
    version: int


class LogisticsIssueList(BaseModel):
    items: list[LogisticsIssueOut]


# --- notifications and confirmation requests ----------------------------------------------
Channel = Literal["whatsapp", "secure_link"]
Language = Literal["en", "hi", "gu"]


class ShipmentNotificationRequest(_Strict):
    channels: list[Channel] = Field(min_length=1)
    template_code: Literal["dispatch_update", "dispatch_update_en"] = "dispatch_update"
    language: Language = "en"
    include_tracking_summary: bool = True
    recipient_contact_id: uuid.UUID | None = None


class NotificationAccepted(BaseModel):
    notification_id: uuid.UUID
    status: Literal["queued", "processing"]
    channels: list[str]


class ConfirmationRequestCreate(_Strict):
    channels: list[Channel] = Field(min_length=1)
    expires_in_hours: int = Field(default=72, ge=1, le=336)
    require_otp: bool = False
    language: Language = "en"
    recipient_contact_id: uuid.UUID | None = None


class ConfirmationRequestResult(BaseModel):
    request_id: uuid.UUID
    status: Literal["queued", "sent", "failed"]
    expires_at: datetime
    notification_id: uuid.UUID | None = None
    # Development and test only, never in staging/production: the link itself, so the
    # flow can be tried without a WhatsApp provider.
    preview_url: str | None = None


class NotificationOut(BaseModel):
    id: uuid.UUID
    channel: str
    template_code: str
    event_type: str
    language: str
    recipient: str | None = None
    recipient_name: str | None = None
    send_status: str
    provider: str | None = None
    sent_at: datetime | None = None
    failure_reason: str | None = None
    created_by: EmployeeRef | None = None
    created_at: datetime


class NotificationList(BaseModel):
    items: list[NotificationOut]


# --- confirmation (public and staff-recorded) ---------------------------------------------
ReceiptStatus = Literal["received_complete", "received_with_discrepancy", "not_received"]
Condition = Literal["good", "damaged", "wet", "tampered", "unknown"]
Discrepancy = Annotated[str, StringConstraints(max_length=500, strip_whitespace=True)]


class QuantityValue(_Strict):
    value: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4)]
    unit: str | None = Field(default=None, max_length=30)


class ConfirmationLineIn(_Strict):
    line_ref: int = Field(ge=1, le=1000)
    received_quantity: QuantityValue
    damaged_quantity: QuantityValue | None = None
    discrepancy_reason: Discrepancy | None = None


class _ConfirmationBase(_Strict):
    confirmer_name: Text120
    confirmer_phone: Phone | None = None
    receipt_status: ReceiptStatus
    received_at: datetime | None = None
    condition: Condition | None = None
    notes: Annotated[str, StringConstraints(max_length=2000, strip_whitespace=True)] | None = None
    items: list[ConfirmationLineIn] = Field(default_factory=list, max_length=200)


class PublicConfirmationSubmit(_ConfirmationBase):
    otp: str | None = Field(default=None, max_length=12)
    acknowledgement: Literal[True]


class StaffConfirmationCreate(_ConfirmationBase):
    pass


class PublicConfirmationLine(BaseModel):
    line_ref: int
    description: str
    dispatched_quantity: Quantity


class PublicConfirmationView(BaseModel):
    shipment_reference: str
    dispatch_date: date | None = None
    transporter_name: str | None = None
    lr_number: str | None = None
    items: list[PublicConfirmationLine]
    expires_at: datetime


class DeliveryConfirmationOut(BaseModel):
    id: uuid.UUID | None = None
    shipment_id: uuid.UUID | None = None
    receipt_status: str
    confirmer_name: str
    confirmer_phone: str | None = None
    confirmed_at: datetime
    received_at: datetime | None = None
    condition: str | None = None
    notes: str | None = None
    verification_method: Literal["secure_token", "otp", "verified_whatsapp", "staff_recorded"]
    recorded_by: EmployeeRef | None = None
    items: list[ShipmentLineOut] | None = None


class DeliveryConfirmationList(BaseModel):
    items: list[DeliveryConfirmationOut]


# --- POD ----------------------------------------------------------------------------------
PodType = Literal["signed_pod", "delivery_photo", "lorry_receipt", "eway_bill", "other"]


class PodCreate(_Strict):
    file_id: uuid.UUID
    document_type: PodType
    captured_at: datetime | None = None
    notes: Note | None = None


class PodOut(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    file_id: uuid.UUID
    document_type: PodType
    captured_at: datetime | None = None
    notes: str | None = None
    verification_status: Literal["pending", "verified", "rejected"]
    file: FileOut | None = None
    uploaded_by: EmployeeRef | None = None
    uploaded_at: datetime
    verified_by: EmployeeRef | None = None
    verified_at: datetime | None = None
    rejection_reason: str | None = None
    version: int


class PodList(BaseModel):
    items: list[PodOut]


# --- claims -------------------------------------------------------------------------------
ClaimType = Literal[
    "shortage",
    "damage",
    "non_delivery",
    "wrong_product",
    "quality",
    "freight",
    "rejection",
    "other",
]
ClaimStatus = Literal["open", "under_review", "approved", "rejected", "settled", "closed"]
Resolution = Literal["credit_note", "replacement", "refund", "write_off", "no_action"]


class ClaimCreate(_Strict):
    claim_type: ClaimType
    description: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    claimed_amount: MoneyIn | None = None
    item_details: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    evidence_file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    confirmation_id: uuid.UUID | None = None


class ClaimDecision(_Strict):
    decision: Literal["approved", "rejected"]
    resolution_type: Resolution | None = None
    approved_amount: MoneyIn | None = None
    note: Reason

    @model_validator(mode="after")
    def _validate(self) -> ClaimDecision:
        if self.decision == "approved" and self.resolution_type is None:
            raise ValueError("Say how an approved claim is resolved (resolution_type).")
        if self.decision == "rejected" and (self.resolution_type or self.approved_amount):
            raise ValueError("A rejected claim has no resolution or amount.")
        return self


class ClaimSettle(_Strict):
    settlement_reference: Text60
    note: Note | None = None


class ClaimEvidenceIn(_Strict):
    file_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class ClaimOut(BaseModel):
    id: uuid.UUID
    claim_number: str
    shipment_id: uuid.UUID
    shipment_number: str
    order_number: str
    organisation_id: uuid.UUID
    organisation_name: str
    claim_type: ClaimType
    description: str
    claimed_amount: Money | None = None
    item_details: list[dict[str, Any]]
    evidence_file_ids: list[uuid.UUID]
    evidence: list[FileOut]
    confirmation_id: uuid.UUID | None = None
    status: ClaimStatus
    resolution_type: Resolution | None = None
    approved_amount: Money | None = None
    decision_note: str | None = None
    decided_by: EmployeeRef | None = None
    decided_at: datetime | None = None
    settlement_reference: str | None = None
    settled_by: EmployeeRef | None = None
    settled_at: datetime | None = None
    close_note: str | None = None
    closed_at: datetime | None = None
    raised_by: EmployeeRef | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class ClaimPage(BaseModel):
    items: list[ClaimOut]
    meta: PageMeta


class ClaimHistoryItem(BaseModel):
    old_status: str | None = None
    new_status: str
    changed_by: EmployeeRef | None = None
    changed_at: datetime
    reason: str | None = None


class ClaimHistory(BaseModel):
    items: list[ClaimHistoryItem]
