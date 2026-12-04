"""Request/response models for facilities, batches, stock and adjustments (phase 4a).

Quantities travel as `Quantity{value, unit}` with decimal strings, in the variant's
sales unit (ADR 0007). Differences from the spec are listed in docs/api/openapi-changes.md.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.sales.schemas import (
    Name,
    Note,
    Quantity,
    QuantityIn,
    Reason,
    _require_fields,
    _Strict,
)
from gbo_api.shared.pagination import PageMeta

FacilityType = Literal["warehouse", "manufacturing", "combined", "transit"]
QualityStatus = Literal["pending", "released", "quarantined", "rejected"]
QualityDecision = Literal["released", "quarantined", "rejected"]
Direction = Literal["in", "out"]
AdjustmentStatus = Literal["pending", "approved", "rejected", "cancelled"]
# The spec's movement types; ADR 0007 maps them onto the SQL type plus a direction.
MovementType = Literal[
    "receipt",
    "production_output",
    "production_consumption",
    "dispatch",
    "transfer_in",
    "transfer_out",
    "adjustment_in",
    "adjustment_out",
    "return_in",
]
FacilityCode = Annotated[
    str, StringConstraints(min_length=1, max_length=30, pattern=r"^[A-Za-z0-9._-]+$")
]
BatchNumber = Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]
Reference = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]


# --- facilities ------------------------------------------------------------------------------
class FacilityCreate(_Strict):
    code: FacilityCode
    name: Name
    facility_type: FacilityType = "warehouse"
    active: bool = True


class FacilityPatch(_Strict):
    name: Name | None = None
    facility_type: FacilityType | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _validate(self) -> FacilityPatch:
        _require_fields(self, ("name", "facility_type", "active"))
        return self


class FacilityOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    facility_type: str
    active: bool
    version: int


class FacilityList(BaseModel):
    items: list[FacilityOut]


# --- batches ---------------------------------------------------------------------------------
class BatchCreate(_Strict):
    product_id: uuid.UUID
    batch_number: BatchNumber
    manufacturing_facility_id: uuid.UUID | None = None
    manufacture_date: date | None = None
    expiry_date: date | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> BatchCreate:
        if self.manufacture_date and self.expiry_date and self.expiry_date < self.manufacture_date:
            raise ValueError("expiry_date cannot be before manufacture_date.")
        return self


class BatchQualityIn(_Strict):
    status: QualityDecision
    note: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> BatchQualityIn:
        if self.status != "released" and not self.note:
            raise ValueError("Give a reason when quarantining or rejecting a batch.")
        return self


class BatchOut(BaseModel):
    id: uuid.UUID
    batch_number: str
    product_id: uuid.UUID
    product_name: str
    sku: str
    manufacturing_facility_id: uuid.UUID | None = None
    manufacture_date: date | None = None
    expiry_date: date | None = None
    status: str
    expired: bool
    notes: str | None = None
    quality_decided_by: EmployeeRef | None = None
    quality_decided_at: datetime | None = None
    quality_note: str | None = None
    created_at: datetime
    version: int


class BatchPage(BaseModel):
    items: list[BatchOut]
    meta: PageMeta


# --- stock -----------------------------------------------------------------------------------
class BatchStock(BaseModel):
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    status: str | None = None
    expiry_date: date | None = None
    expired: bool = False
    on_hand: Quantity
    reserved: Quantity
    available: Quantity


class StockRow(BaseModel):
    facility_id: uuid.UUID
    facility_name: str
    product_id: uuid.UUID
    product_name: str
    variant_id: uuid.UUID
    variant_name: str
    sku: str
    on_hand: Quantity
    reserved: Quantity
    available: Quantity
    batches: list[BatchStock]


class StockPage(BaseModel):
    items: list[StockRow]
    meta: PageMeta


class StockAvailability(BaseModel):
    product_id: uuid.UUID
    variant_id: uuid.UUID
    facility_id: uuid.UUID | None = None
    on_hand: Quantity
    reserved: Quantity
    available: Quantity
    as_of: datetime
    batches: list[BatchStock]


class MovementOut(BaseModel):
    id: uuid.UUID
    facility_id: uuid.UUID
    facility_name: str
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    sku: str | None = None
    variant_name: str | None = None
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    movement_type: str
    direction: Direction
    quantity: Quantity
    reference_type: str | None = None
    reference_id: uuid.UUID | None = None
    reference_number: str | None = None
    notes: str | None = None
    recorded_at: datetime
    created_by: EmployeeRef | None = None


class MovementPage(BaseModel):
    items: list[MovementOut]
    meta: PageMeta


class ReceiptCreate(_Strict):
    facility_id: uuid.UUID
    variant_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    quantity: QuantityIn
    reference: Reference = Field(description="GRN, supplier invoice or 'Opening stock'.")
    notes: Note | None = None


class TransferCreate(_Strict):
    from_facility_id: uuid.UUID
    to_facility_id: uuid.UUID
    variant_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    quantity: QuantityIn
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> TransferCreate:
        if self.from_facility_id == self.to_facility_id:
            raise ValueError("Choose two different facilities.")
        return self


class StockPosted(BaseModel):
    movements: list[MovementOut]


# --- adjustments -----------------------------------------------------------------------------
class AdjustmentCreate(_Strict):
    facility_id: uuid.UUID
    variant_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    direction: Direction
    quantity: QuantityIn
    reason: Reason


class AdjustmentDecision(_Strict):
    decision: Literal["approve", "reject"]
    note: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> AdjustmentDecision:
        if self.decision == "reject" and not self.note:
            raise ValueError("Give a reason when rejecting.")
        return self


class AdjustmentOut(BaseModel):
    id: uuid.UUID
    adjustment_number: str
    facility_id: uuid.UUID
    facility_name: str
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    product_name: str
    variant_name: str
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    direction: Direction
    quantity: Quantity
    reason: str
    status: AdjustmentStatus
    requested_by: EmployeeRef | None = None
    requested_at: datetime
    decided_by: EmployeeRef | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    movement_id: uuid.UUID | None = None
    version: int


class AdjustmentPage(BaseModel):
    items: list[AdjustmentOut]
    meta: PageMeta
