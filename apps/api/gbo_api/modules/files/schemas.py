"""File upload intents and stored-file metadata (spec UploadIntentCreate / UploadIntent)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from gbo_api.modules.crm.schemas import EmployeeRef
from gbo_api.modules.sales.schemas import _Strict

Purpose = Literal[
    "pod", "claim_evidence", "agronomy_photo", "product_document", "export_document", "other"
]


class UploadIntentCreate(_Strict):
    file_name: str = Field(min_length=1, max_length=200)
    content_type: str = Field(min_length=1, max_length=100)
    size_bytes: int = Field(ge=1)
    purpose: Purpose
    related_entity_type: Literal["shipment", "claim"] | None = None
    related_entity_id: uuid.UUID | None = None


class UploadIntent(BaseModel):
    file_id: uuid.UUID
    upload_url: str
    expires_at: datetime
    required_headers: dict[str, str]


class FileOut(BaseModel):
    id: uuid.UUID
    file_name: str
    content_type: str | None = None
    size_bytes: int | None = None
    purpose: str
    status: str
    scan_status: str
    checksum_sha256: str | None = None
    uploaded_by: EmployeeRef | None = None
    uploaded_at: datetime
