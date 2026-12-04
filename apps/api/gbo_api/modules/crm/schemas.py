"""Request/response models. Field names follow the supplied OpenAPI where it defines them;
additions are listed in docs/api/openapi-changes.md."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from gbo_api.modules.crm import normalise
from gbo_api.modules.crm.normalise import GSTIN_PATTERN
from gbo_api.shared.pagination import PageMeta

OrganisationType = Literal[
    "farmer",
    "retailer",
    "dealer",
    "distributor",
    "super_stockist",
    "oem",
    "private_label",
    "institutional_buyer",
    "export_buyer",
    "supplier",
    "transporter",
    "other",
    "exporter",
    "importer",
    "institution",
]
OrganisationStatus = Literal["prospect", "active", "on_hold", "inactive", "blocked"]
OrganisationRoleCode = Literal[
    "customer",
    "farmer",
    "dealer",
    "distributor",
    "supplier",
    "transporter",
    "export_buyer",
    "oem",
    "institutional_buyer",
]
Language = Literal["en", "hi", "gu"]
LeadStatus = Literal["new", "assigned", "contacted", "qualified", "converted", "lost", "junk"]
LeadPatchStatus = Literal["new", "assigned", "contacted", "qualified", "lost", "junk"]
Priority = Literal["low", "normal", "high", "urgent"]
ActivityType = Literal["call", "whatsapp", "email", "meeting", "visit", "note", "task"]
AddressType = Literal["billing", "delivery", "registered", "other"]
DuplicateCheck = Literal["new_record", "possible_duplicate", "matched_existing"]

Phone = Field(default=None, max_length=30)
# Upper-cased and de-spaced before the format check, so "24aaact1234c1z5" is accepted.
GstinStr = Annotated[
    str,
    BeforeValidator(lambda v: normalise.gstin(v) if isinstance(v, str) else v),
    StringConstraints(pattern=GSTIN_PATTERN),
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _require_fields(model: BaseModel) -> None:
    if not model.model_fields_set:
        raise ValueError("Provide at least one field to update.")


# --- reference data ------------------------------------------------------------------
class LeadSourceOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class LeadSourceList(BaseModel):
    items: list[LeadSourceOut]


class TerritoryCreate(_Strict):
    name: str = Field(min_length=1, max_length=120)
    territory_type: Literal[
        "country", "state", "district", "taluka", "city", "sales_zone", "custom"
    ]
    parent_id: uuid.UUID | None = None
    country_code: str | None = Field(default="IN", pattern=r"^[A-Z]{2}$")


class TerritoryOut(BaseModel):
    id: uuid.UUID
    name: str
    territory_type: str
    parent_id: uuid.UUID | None
    country_code: str | None
    is_active: bool


class TerritoryList(BaseModel):
    items: list[TerritoryOut]


class EmployeeRef(BaseModel):
    id: uuid.UUID
    full_name: str
    employee_code: str | None = None


class EmployeeRefList(BaseModel):
    items: list[EmployeeRef]


# --- organisations ---------------------------------------------------------------------
class OrganisationCreate(_Strict):
    name: str = Field(min_length=1, max_length=200)
    organisation_type: OrganisationType
    roles: list[OrganisationRoleCode] = Field(default_factory=list, max_length=9)
    phone: str | None = Phone
    email: EmailStr | None = None
    gstin: GstinStr | None = None
    country_code: str = Field(default="IN", pattern=r"^[A-Z]{2}$")
    territory_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)


class OrganisationPatch(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    organisation_type: OrganisationType | None = None
    status: OrganisationStatus | None = None
    phone: str | None = Phone
    email: EmailStr | None = None
    gstin: GstinStr | None = None
    territory_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _validate(self) -> OrganisationPatch:
        _require_fields(self)
        for name in ("name", "organisation_type", "status"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null.")
        return self


class OrganisationOut(BaseModel):
    id: uuid.UUID
    organisation_code: str | None
    name: str
    organisation_type: str
    roles: list[str]
    phone: str | None
    email: str | None
    gstin: str | None
    country_code: str
    territory_id: uuid.UUID | None
    notes: str | None
    status: str
    owner: EmployeeRef | None
    created_at: datetime
    updated_at: datetime
    version: int


class OrganisationPage(BaseModel):
    items: list[OrganisationOut]
    meta: PageMeta


# --- contacts and addresses ------------------------------------------------------------
class ContactCreate(_Strict):
    name: str = Field(min_length=1, max_length=200)
    designation: str | None = Field(default=None, max_length=120)
    phone: str | None = Phone
    whatsapp: str | None = Phone
    email: EmailStr | None = None
    is_primary: bool = False
    preferred_language: Language | None = None
    # The contact agreed to receive WhatsApp messages from GBO (required before any is sent).
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_source: str | None = Field(default=None, max_length=200)


class ContactPatch(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    designation: str | None = Field(default=None, max_length=120)
    phone: str | None = Phone
    whatsapp: str | None = Phone
    email: EmailStr | None = None
    is_primary: bool | None = None
    is_active: bool | None = None
    preferred_language: Language | None = None
    whatsapp_opt_in: bool | None = None
    whatsapp_opt_in_source: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _validate(self) -> ContactPatch:
        _require_fields(self)
        for name in ("name", "is_primary", "is_active"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null.")
        return self


class ContactOut(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID
    name: str
    designation: str | None
    phone: str | None
    whatsapp: str | None
    email: str | None
    is_primary: bool
    is_active: bool
    preferred_language: str | None
    whatsapp_opt_in: bool = False
    whatsapp_opt_in_at: datetime | None = None
    whatsapp_opt_in_source: str | None = None
    version: int


class ContactList(BaseModel):
    items: list[ContactOut]


class AddressCreate(_Strict):
    address_type: AddressType
    label: str | None = Field(default=None, max_length=80)
    line1: str = Field(min_length=1, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    village_city: str | None = Field(default=None, max_length=120)
    district: str | None = Field(default=None, max_length=120)
    state_region: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, pattern=r"^[0-9A-Za-z -]{3,12}$")
    country_code: str = Field(default="IN", pattern=r"^[A-Z]{2}$")
    gst_state_code: str | None = Field(default=None, pattern=r"^[0-9]{2}$")
    is_default: bool = False


class AddressOut(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID
    address_type: str
    label: str | None
    line1: str
    line2: str | None
    village_city: str | None
    district: str | None
    state_region: str | None
    postal_code: str | None
    country_code: str
    gst_state_code: str | None
    is_default: bool
    is_active: bool
    version: int


class AddressList(BaseModel):
    items: list[AddressOut]


# --- leads -----------------------------------------------------------------------------
class LeadCreate(_Strict):
    name: str = Field(min_length=1, max_length=200)
    phone: str | None = Phone
    email: EmailStr | None = None
    organisation_name: str | None = Field(default=None, max_length=200)
    organisation_type: OrganisationType | None = None
    gstin: GstinStr | None = None
    source: str = Field(min_length=1, max_length=40)
    source_detail: str | None = Field(default=None, max_length=200)
    campaign: str | None = Field(default=None, max_length=120)
    crop_interest: list[str] = Field(default_factory=list, max_length=20)
    territory_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    priority: Priority = "normal"
    next_follow_up_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _contact_route(self) -> LeadCreate:
        if not self.phone and not self.email:
            raise ValueError("Provide a phone number or an email address.")
        self.crop_interest = [c.strip() for c in self.crop_interest if c.strip()]
        return self


class LeadPatch(_Strict):
    # Contact details: fixable until the lead is converted. Changing a match key
    # (phone, email, GSTIN, business name) re-runs duplicate matching.
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Phone
    email: EmailStr | None = None
    organisation_name: str | None = Field(default=None, max_length=200)
    organisation_type: OrganisationType | None = None
    gstin: GstinStr | None = None
    source_detail: str | None = Field(default=None, max_length=200)
    campaign: str | None = Field(default=None, max_length=120)
    crop_interest: list[str] | None = Field(default=None, max_length=20)
    status: LeadPatchStatus | None = None
    owner_id: uuid.UUID | None = None
    priority: Priority | None = None
    territory_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)
    next_follow_up_at: datetime | None = None
    lost_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _validate(self) -> LeadPatch:
        _require_fields(self)
        for name in ("status", "priority", "name", "crop_interest"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null.")
        if self.crop_interest is not None:
            self.crop_interest = [c.strip() for c in self.crop_interest if c.strip()]
        return self


class DuplicateMatchOut(BaseModel):
    id: uuid.UUID
    organisation_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    label: str
    match_reason: str
    reasons: list[str]
    status: Literal["pending", "confirmed", "dismissed"]
    resolved_by: EmployeeRef | None
    resolved_at: datetime | None
    resolution_note: str | None


class LeadOut(BaseModel):
    id: uuid.UUID
    lead_number: str
    name: str | None
    phone: str | None
    email: str | None
    organisation_name: str | None
    organisation_type: str | None
    gstin: str | None
    source: str | None
    source_name: str | None
    source_detail: str | None
    campaign: str | None
    crop_interest: list[str]
    territory_id: uuid.UUID | None
    owner_id: uuid.UUID | None
    owner: EmployeeRef | None
    status: LeadStatus
    priority: str
    next_follow_up_at: datetime | None
    notes: str | None
    lost_reason: str | None
    duplicate_check: Literal["new_record", "possible_duplicate", "reviewed"]
    matched_organisation_id: uuid.UUID | None
    organisation_id: uuid.UUID | None
    contact_id: uuid.UUID | None
    converted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    created_by: uuid.UUID | None
    version: int


class LeadDetail(LeadOut):
    possible_matches: list[DuplicateMatchOut]


class LeadPage(BaseModel):
    items: list[LeadOut]
    meta: PageMeta


class CaptureMatch(BaseModel):
    organisation_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    match_reason: str
    label: str


class LeadCaptureResult(BaseModel):
    lead: LeadOut
    duplicate_check: DuplicateCheck
    possible_matches: list[CaptureMatch]


class DuplicateResolve(_Strict):
    decision: Literal["confirmed", "dismissed"]
    note: str | None = Field(default=None, max_length=1000)


class ActivityCreate(_Strict):
    activity_type: ActivityType
    subject: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)
    outcome: str | None = Field(default=None, max_length=500)
    occurred_at: datetime
    next_follow_up_at: datetime | None = None
    assigned_to: uuid.UUID | None = None


class ActivityOut(BaseModel):
    id: uuid.UUID
    lead_id: uuid.UUID | None
    organisation_id: uuid.UUID | None
    activity_type: str
    subject: str
    notes: str | None
    outcome: str | None
    occurred_at: datetime | None
    next_follow_up_at: datetime | None
    assigned_to: uuid.UUID | None
    status: str
    created_by: uuid.UUID | None
    created_by_name: str | None
    created_at: datetime


class ActivityList(BaseModel):
    items: list[ActivityOut]


class LeadConvertRequest(_Strict):
    existing_organisation_id: uuid.UUID | None = None
    create_organisation: OrganisationCreate | None = None
    primary_contact: ContactCreate | None = None

    @model_validator(mode="after")
    def _one_route(self) -> LeadConvertRequest:
        existing = self.existing_organisation_id is not None
        new = self.create_organisation is not None
        if existing == new:
            raise ValueError("Provide either existing_organisation_id or create_organisation.")
        if new and self.primary_contact is None:
            raise ValueError("primary_contact is required with create_organisation.")
        return self


class LeadConvertResult(BaseModel):
    lead_id: uuid.UUID
    organisation_id: uuid.UUID
    contact_id: uuid.UUID | None
    result: Literal["linked_existing", "created_new"]


# --- customer 360 ---------------------------------------------------------------------
class Customer360(BaseModel):
    organisation: OrganisationOut
    contacts: list[ContactOut]
    addresses: list[AddressOut]
    leads: list[LeadOut]
    activities: list[ActivityOut]
    not_yet_available: list[str]
