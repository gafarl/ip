"""Request/response models for dispatches (phase 4a).

The spec's DispatchCreate also carries transporter, vehicle, LR number and freight; those
belong to the shipment and arrive in phase 4b (docs/api/openapi-changes.md).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.sales.schemas import Note, Quantity, QuantityIn, _require_fields, _Strict
from gbo_api.shared.pagination import PageMeta

DispatchStatus = Literal["planned", "picking", "packed", "ready", "dispatched", "cancelled"]
DispatchStep = Literal["picking", "packed", "ready", "dispatched"]
DocRef = Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]


class DispatchLineIn(_Strict):
    order_item_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    quantity: QuantityIn


class DispatchCreate(_Strict):
    order_id: uuid.UUID
    facility_id: uuid.UUID
    dispatch_date: date | None = None
    invoice_reference: DocRef | None = None
    eway_bill_number: DocRef | None = None
    notes: Note | None = None
    items: list[DispatchLineIn] = Field(min_length=1, max_length=200)


class DispatchPatch(_Strict):
    dispatch_date: date | None = None
    invoice_reference: DocRef | None = None
    eway_bill_number: DocRef | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> DispatchPatch:
        _require_fields(self)
        return self


class DispatchStatusIn(_Strict):
    status: DispatchStep


class DispatchLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    order_item_id: uuid.UUID
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    description: str | None = None
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    quantity: Quantity
    reservation_status: str | None = None


class DispatchOut(BaseModel):
    id: uuid.UUID
    dispatch_number: str
    order_id: uuid.UUID
    order_number: str
    organisation_id: uuid.UUID
    organisation_name: str
    facility_id: uuid.UUID
    facility_name: str
    dispatch_date: date | None = None
    status: DispatchStatus
    invoice_reference: str | None = None
    eway_bill_number: str | None = None
    notes: str | None = None
    items: list[DispatchLineOut]
    dispatched_at: datetime | None = None
    dispatched_by: EmployeeRef | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    shipment_id: uuid.UUID | None = None
    shipment_number: str | None = None
    shipment_status: str | None = None
    created_by: EmployeeRef | None = None
    created_at: datetime
    updated_at: datetime
    version: int


class DispatchPage(BaseModel):
    items: list[DispatchOut]
    meta: PageMeta


class DispatchStatusChangeOut(BaseModel):
    old_status: str | None = None
    new_status: str
    changed_by: EmployeeRef | None = None
    changed_at: datetime
    reason: str | None = None


class DispatchHistory(BaseModel):
    items: list[DispatchStatusChangeOut]


class FulfilmentLine(BaseModel):
    order_item_id: uuid.UUID
    line_no: int
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    description: str | None = None
    batch_tracked: bool
    ordered: Quantity
    in_open_dispatches: Quantity
    dispatched: Quantity
    remaining: Quantity


class Fulfilment(BaseModel):
    order_id: uuid.UUID
    order_number: str
    organisation_id: uuid.UUID
    organisation_name: str
    status: str
    dispatchable: bool
    lines: list[FulfilmentLine]


class DispatchQueue(BaseModel):
    items: list[Fulfilment]
    meta: PageMeta
