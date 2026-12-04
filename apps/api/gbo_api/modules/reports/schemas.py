"""Response models for the command centre (phase 7, ADR 0012). Read-only: nothing here is a request body."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel


class Kpi(BaseModel):
    key: str
    label: str
    value: str  # text, so decimals and large amounts never lose precision
    definition: str


class BreakdownRow(BaseModel):
    label: str
    count: int


class Breakdown(BaseModel):
    title: str
    rows: list[BreakdownRow]


class Section(BaseModel):
    key: str
    title: str
    source: str
    scope: str
    as_of: datetime
    kpis: list[Kpi]
    breakdowns: list[Breakdown]
    report: str | None = None  # the export that backs this section


class Dashboard(BaseModel):
    from_date: date
    to_date: date
    facility_id: uuid.UUID | None = None
    generated_at: datetime
    sections: list[Section]
    omitted_sections: list[str]
    not_included: list[str]
    status_note: str


class ReportInfo(BaseModel):
    key: str
    title: str
    description: str
    filters: list[str]
