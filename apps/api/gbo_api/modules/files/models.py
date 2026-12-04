"""Stored files (core.file_objects): POD documents and claim evidence in phase 4b."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from gbo_api.shared.database import Base


class FileObject(Base):
    __tablename__ = "file_objects"
    __table_args__ = {"schema": "core"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    object_key: Mapped[str] = mapped_column(Text)
    original_filename: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    declared_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("core.employees.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    access_classification: Mapped[str] = mapped_column(Text, default="internal")
    purpose: Mapped[str] = mapped_column(Text, default="other")
    status: Mapped[str] = mapped_column(Text, default="pending_upload")
    scan_status: Mapped[str] = mapped_column(Text, default="not_scanned")
    storage_backend: Mapped[str] = mapped_column(Text, default="local")
    upload_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    related_entity_type: Mapped[str | None] = mapped_column(Text)
    related_entity_id: Mapped[uuid.UUID | None] = mapped_column()
