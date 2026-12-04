"""Request/response models for BOMs, production orders and QC (phase 6a).

Quantities are `Quantity{value, unit}` decimal strings in the variant's sales unit
(ADR 0007, ADR 0010). Differences from the spec are in docs/api/openapi-changes.md.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.sales.schemas import (
    Note,
    Quantity,
    QuantityIn,
    Reason,
    _require_fields,
    _Strict,
)
from gbo_api.shared.pagination import PageMeta

BomStatus = Literal["draft", "approved", "retired"]
ProductionStatus = Literal["planned", "released", "in_progress", "completed", "cancelled"]
Outcome = Literal["pass", "fail"]
BatchNumber = Annotated[str, StringConstraints(min_length=1, max_length=60, strip_whitespace=True)]
Parameter = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]
Limit = Annotated[Decimal, Field(max_digits=18, decimal_places=6)]


# --- BOMs ------------------------------------------------------------------------------------
class BomItemIn(_Strict):
    input_variant_id: uuid.UUID
    quantity: QuantityIn


class BomCreate(_Strict):
    output_variant_id: uuid.UUID
    output_quantity: QuantityIn
    items: Annotated[list[BomItemIn], Field(min_length=1, max_length=100)]
    notes: Note | None = None


class BomPatch(_Strict):
    output_quantity: QuantityIn | None = None
    items: Annotated[list[BomItemIn], Field(min_length=1, max_length=100)] | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> BomPatch:
        _require_fields(self, ("output_quantity", "items"))
        return self


class BomRetire(_Strict):
    reason: Reason


class BomItemOut(BaseModel):
    id: uuid.UUID
    line_no: int
    input_variant_id: uuid.UUID
    sku: str
    name: str
    quantity: Quantity


class BomOut(BaseModel):
    id: uuid.UUID
    bom_version: str
    status: BomStatus
    product_id: uuid.UUID
    output_variant_id: uuid.UUID
    output_sku: str
    output_name: str
    output_quantity: Quantity
    items: list[BomItemOut]
    notes: str | None = None
    created_by: EmployeeRef | None = None
    approved_by: EmployeeRef | None = None
    approved_at: datetime | None = None
    retired_at: datetime | None = None
    created_at: datetime
    version: int


class BomPage(BaseModel):
    items: list[BomOut]
    meta: PageMeta


# --- production orders -----------------------------------------------------------------------
class ProductionOrderCreate(_Strict):
    facility_id: uuid.UUID
    bom_id: uuid.UUID
    planned_quantity: QuantityIn
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> ProductionOrderCreate:
        if self.planned_start and self.planned_end and self.planned_end < self.planned_start:
            raise ValueError("planned_end cannot be before planned_start.")
        return self


class ProductionCancel(_Strict):
    reason: Reason


class MaterialLineIn(_Strict):
    bom_item_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    quantity: QuantityIn
    notes: Note | None = None


class MaterialIssueCreate(_Strict):
    lines: Annotated[list[MaterialLineIn], Field(min_length=1, max_length=100)]


class ProductionCompletion(_Strict):
    actual_output: QuantityIn
    batch_number: BatchNumber
    manufacture_date: date
    expiry_date: date | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> ProductionCompletion:
        if self.expiry_date and self.expiry_date < self.manufacture_date:
            raise ValueError("expiry_date cannot be before manufacture_date.")
        return self


class MaterialRequirement(BaseModel):
    bom_item_id: uuid.UUID
    line_no: int
    input_variant_id: uuid.UUID
    sku: str
    name: str
    required: Quantity
    issued: Quantity


class MaterialIssueOut(BaseModel):
    id: uuid.UUID
    bom_item_id: uuid.UUID
    sku: str
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    quantity: Quantity
    issued_by: EmployeeRef | None = None
    issued_at: datetime
    notes: str | None = None


class ProductionOrderOut(BaseModel):
    id: uuid.UUID
    production_order_number: str
    status: ProductionStatus
    facility_id: uuid.UUID
    facility_name: str
    bom_id: uuid.UUID
    bom_version: str
    product_id: uuid.UUID
    variant_id: uuid.UUID
    sku: str
    name: str
    planned_quantity: Quantity
    actual_output: Quantity | None = None
    output_batch_id: uuid.UUID | None = None
    output_batch_number: str | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    completed_at: datetime | None = None
    cancel_reason: str | None = None
    notes: str | None = None
    created_by: EmployeeRef | None = None
    completed_by: EmployeeRef | None = None
    created_at: datetime
    materials: list[MaterialRequirement] = []
    issues: list[MaterialIssueOut] = []
    version: int


class ProductionOrderPage(BaseModel):
    items: list[ProductionOrderOut]
    meta: PageMeta


# --- QC --------------------------------------------------------------------------------------
class QcTestCreate(_Strict):
    parameter: Parameter
    unit: Annotated[str, StringConstraints(max_length=30, strip_whitespace=True)] | None = None
    spec_min: Limit | None = None
    spec_max: Limit | None = None
    result_value: Limit | None = None
    result_text: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    outcome: Outcome
    note: Note | None = None

    @model_validator(mode="after")
    def _validate(self) -> QcTestCreate:
        if self.result_value is None and not self.result_text:
            raise ValueError("Give a result_value or a result_text.")
        if (
            self.spec_min is not None
            and self.spec_max is not None
            and self.spec_min > self.spec_max
        ):
            raise ValueError("spec_min cannot be above spec_max.")
        if self.result_value is not None and (
            self.spec_min is not None or self.spec_max is not None
        ):
            inside = (self.spec_min is None or self.result_value >= self.spec_min) and (
                self.spec_max is None or self.result_value <= self.spec_max
            )
            if inside != (self.outcome == "pass"):
                raise ValueError(
                    "outcome does not match the result and the limits given "
                    f"({'inside' if inside else 'outside'} the limits)."
                )
        return self


class QcTestOut(BaseModel):
    id: uuid.UUID
    batch_id: uuid.UUID
    production_order_id: uuid.UUID | None = None
    parameter: str
    unit: str | None = None
    spec_min: str | None = None
    spec_max: str | None = None
    result_value: str | None = None
    result_text: str | None = None
    outcome: Outcome
    tested_by: EmployeeRef | None = None
    tested_at: datetime
    note: str | None = None
    superseded: bool = False


class QcSummary(BaseModel):
    batch_id: uuid.UUID
    batch_number: str
    batch_status: str
    from_production: bool
    tests: list[QcTestOut]
    ready_for_release: bool
    blockers: list[str]


# --- genealogy -------------------------------------------------------------------------------
class GenealogyInput(BaseModel):
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    sku: str
    name: str
    quantity: Quantity


class GenealogyOrderRef(BaseModel):
    id: uuid.UUID
    production_order_number: str
    status: str
    output_batch_id: uuid.UUID | None = None
    output_batch_number: str | None = None


class Genealogy(BaseModel):
    batch_id: uuid.UUID
    batch_number: str
    produced_by: GenealogyOrderRef | None = None
    inputs: list[GenealogyInput] = []
    used_in: list[GenealogyOrderRef] = []
