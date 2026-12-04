"""Request/response models for farms, cases and recommendations (phase 6b, ADR 0011).

Author, reviewer and `review_status` never come from the client. Differences from the spec
are in docs/api/openapi-changes.md.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.sales.schemas import Note, Reason, _require_fields, _Strict
from gbo_api.shared.pagination import PageMeta

CaseStatus = Literal[
    "open",
    "assigned",
    "investigating",
    "recommendation_given",
    "follow_up",
    "resolved",
    "closed",
]
Severity = Literal["low", "medium", "high", "critical"]
ReviewStatus = Literal["pending_review", "approved", "rejected"]
Outcome = Literal["effective", "partly_effective", "not_effective", "unknown"]

Short = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=4000, strip_whitespace=True)]
Item = Annotated[str, StringConstraints(min_length=1, max_length=500, strip_whitespace=True)]
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
AttrValue = str | int | float | bool | list[str]


def _check_attributes(value: dict[str, Any]) -> dict[str, Any]:
    """Crop-specific facts as a small flat object of text, numbers, booleans or text lists."""
    if len(value) > 30:
        raise ValueError("At most 30 attributes.")
    for key, item in value.items():
        if not _KEY.match(key):
            raise ValueError(f"Attribute name {key!r} must be lower-case letters, digits, '_'.")
        if isinstance(item, str) and len(item) > 500:
            raise ValueError(f"Attribute {key!r} is too long.")
        if isinstance(item, list) and (len(item) > 30 or any(len(x) > 200 for x in item)):
            raise ValueError(f"Attribute {key!r} has too many or too long entries.")
    return value


Attributes = Annotated[dict[str, AttrValue], Field(max_length=30)]


class _WithAttributes(_Strict):
    @field_validator("attributes", check_fields=False)
    @classmethod
    def _attrs(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if value is None else _check_attributes(value)


# --- farms -----------------------------------------------------------------------------------
class FarmCreate(_WithAttributes):
    organisation_id: uuid.UUID
    farm_name: Short | None = None
    primary_crop: Short | None = None
    variety: Short | None = None
    irrigation_source: Short | None = None
    location_text: Note | None = None
    area: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=3)] | None = None
    area_uom: Short | None = None
    latitude: Annotated[Decimal, Field(ge=-90, le=90, max_digits=10, decimal_places=7)] | None = (
        None
    )
    longitude: (
        Annotated[Decimal, Field(ge=-180, le=180, max_digits=10, decimal_places=7)] | None
    ) = None
    attributes: Attributes = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate(self) -> FarmCreate:
        if (self.area is None) != (self.area_uom is None):
            raise ValueError("Give both area and area_uom, or neither.")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Give both latitude and longitude, or neither.")
        return self


class FarmPatch(_WithAttributes):
    farm_name: Short | None = None
    primary_crop: Short | None = None
    variety: Short | None = None
    irrigation_source: Short | None = None
    location_text: Note | None = None
    area: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=3)] | None = None
    area_uom: Short | None = None
    attributes: Attributes | None = None

    @model_validator(mode="after")
    def _validate(self) -> FarmPatch:
        _require_fields(self, ("attributes",))
        return self


class FarmOut(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID
    organisation_name: str
    farm_name: str | None = None
    primary_crop: str | None = None
    variety: str | None = None
    irrigation_source: str | None = None
    location_text: str | None = None
    area: str | None = None
    area_uom: str | None = None
    latitude: str | None = None
    longitude: str | None = None
    attributes: dict[str, Any]
    created_by: EmployeeRef | None = None
    created_at: datetime
    version: int


class FarmPage(BaseModel):
    items: list[FarmOut]
    meta: PageMeta


# --- recommendations -------------------------------------------------------------------------
class RecommendationItemIn(_Strict):
    """One product line. `dose` is free text exactly as GBO's agronomist writes it."""

    product_id: uuid.UUID | None = None
    product_name: Short | None = None
    dose: Short | None = None
    application_method: Short | None = None
    timing: Short | None = None

    @model_validator(mode="after")
    def _validate(self) -> RecommendationItemIn:
        if not self.model_fields_set:
            raise ValueError("A product line cannot be empty.")
        return self


class RecommendationItemOut(BaseModel):
    product_id: uuid.UUID | None = None
    product_name: str | None = None
    dose: str | None = None
    application_method: str | None = None
    timing: str | None = None


class RecommendationCreate(_Strict):
    recommendation_text: Text
    items: Annotated[list[RecommendationItemIn], Field(max_length=20)] = Field(default_factory=list)
    safety_notes: Note | None = None
    source_references: Annotated[list[Item], Field(max_length=20)] = Field(default_factory=list)
    ai_generated: bool = False
    follow_up_date: date | None = None


class RecommendationPatch(_Strict):
    recommendation_text: Text | None = None
    items: Annotated[list[RecommendationItemIn], Field(max_length=20)] | None = None
    safety_notes: Note | None = None
    source_references: Annotated[list[Item], Field(max_length=20)] | None = None
    ai_generated: bool | None = None
    follow_up_date: date | None = None

    @model_validator(mode="after")
    def _validate(self) -> RecommendationPatch:
        _require_fields(self, ("recommendation_text", "items", "source_references", "ai_generated"))
        return self


class ReviewReject(_Strict):
    reason: Reason


class ReviewApprove(_Strict):
    note: Note | None = None


class OutcomeRecord(_Strict):
    outcome: Outcome
    notes: Note | None = None
    follow_up_date: date | None = None


class RecommendationOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    case_number: str
    recommendation_text: str
    items: list[RecommendationItemOut]
    safety_notes: str | None = None
    source_references: list[str]
    ai_generated: bool
    author: EmployeeRef | None = None
    created_at: datetime
    review_status: ReviewStatus
    reviewed_by: EmployeeRef | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    follow_up_date: date | None = None
    outcome: Outcome | None = None
    outcome_notes: str | None = None
    outcome_recorded_by: EmployeeRef | None = None
    outcome_recorded_at: datetime | None = None
    version: int


class RecommendationPage(BaseModel):
    items: list[RecommendationOut]
    meta: PageMeta


# --- cases -----------------------------------------------------------------------------------
class CaseCreate(_WithAttributes):
    organisation_id: uuid.UUID
    farm_id: uuid.UUID | None = None
    crop: Short
    variety: Short | None = None
    plant_age_years: (
        Annotated[Decimal, Field(ge=0, le=1000, max_digits=8, decimal_places=2)] | None
    ) = None
    growth_stage: Short | None = None
    problem_summary: Text
    symptoms: Annotated[list[Item], Field(max_length=30)] = Field(default_factory=list)
    severity: Severity | None = None
    attributes: Attributes = Field(default_factory=dict)
    assigned_to: uuid.UUID | None = None


class CasePatch(_WithAttributes):
    variety: Short | None = None
    plant_age_years: (
        Annotated[Decimal, Field(ge=0, le=1000, max_digits=8, decimal_places=2)] | None
    ) = None
    growth_stage: Short | None = None
    problem_summary: Text | None = None
    symptoms: Annotated[list[Item], Field(max_length=30)] | None = None
    severity: Severity | None = None
    attributes: Attributes | None = None
    assigned_to: uuid.UUID | None = None
    status: Literal["investigating", "follow_up", "resolved", "closed"] | None = None

    @model_validator(mode="after")
    def _validate(self) -> CasePatch:
        _require_fields(self, ("problem_summary", "symptoms", "attributes", "status"))
        return self


class CaseOut(BaseModel):
    id: uuid.UUID
    case_number: str
    status: CaseStatus
    organisation_id: uuid.UUID
    organisation_name: str
    farm_id: uuid.UUID | None = None
    farm_name: str | None = None
    crop: str
    variety: str | None = None
    plant_age_years: str | None = None
    growth_stage: str | None = None
    problem_summary: str
    symptoms: list[str]
    severity: Severity | None = None
    attributes: dict[str, Any]
    assigned_to: EmployeeRef | None = None
    created_by: EmployeeRef | None = None
    opened_at: datetime
    resolved_at: datetime | None = None
    recommendation_count: int = 0
    pending_review_count: int = 0
    recommendations: list[RecommendationOut] | None = None
    version: int


class CasePage(BaseModel):
    items: list[CaseOut]
    meta: PageMeta
