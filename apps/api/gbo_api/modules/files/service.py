"""Upload intents, signed uploads and authorised downloads.

Flow: POST /files/upload-intents validates name, type and size and returns a short-lived
signed URL; the client PUTs the bytes there; the server checks the size, the declared type
and the file's own signature bytes, stores a SHA-256 checksum and marks it uploaded. Only an
uploaded file can be attached to a POD or claim. Files are never public.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from gbo_api.config import DeliverySettings
from gbo_api.modules.audit import service as audit
from gbo_api.modules.files.models import FileObject
from gbo_api.modules.files.schemas import FileOut, UploadIntentCreate
from gbo_api.modules.files.storage import storage_for
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.sales import documents as docs
from gbo_api.shared import signing
from gbo_api.shared.errors import ApiError, conflict, forbidden, not_found

PURPOSE = "file-upload"
# Who may upload and read each purpose. Other purposes arrive with their modules.
UPLOAD_PERMISSION = {"pod": "logistics.pod.manage", "claim_evidence": "logistics.claims.raise"}
READ_PERMISSION = {"pod": "logistics.shipments.read", "claim_evidence": "logistics.shipments.read"}
ALLOWED_TYPES = {
    "application/pdf": (b"%PDF-",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/webp": (b"RIFF",),
}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def _invalid(message: str, field: str) -> ApiError:
    return docs.validation_error(message, field)


def clean_name(name: str) -> str:
    cleaned = _SAFE_NAME.sub("_", name.replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    return cleaned[:200] or "file"


def _sniff_ok(content_type: str, data: bytes) -> bool:
    if not any(data.startswith(sig) for sig in ALLOWED_TYPES.get(content_type, ())):
        return False
    return content_type != "image/webp" or data[8:12] == b"WEBP"


def create_intent(
    session: Session,
    principal: Principal,
    settings: DeliverySettings,
    data: UploadIntentCreate,
) -> tuple[FileObject, str, datetime]:
    permission = UPLOAD_PERMISSION.get(data.purpose)
    if permission is None:
        raise _invalid("Uploads for this purpose are not available yet.", "purpose")
    if not principal.has_permission(permission):
        raise forbidden()
    content_type = data.content_type.split(";")[0].strip().lower()
    if content_type not in ALLOWED_TYPES:
        raise _invalid("Upload a PDF, JPEG, PNG or WebP file.", "content_type")
    if data.size_bytes > settings.max_upload_bytes:
        limit = settings.max_upload_bytes // (1024 * 1024)
        raise _invalid(f"Files can be at most {limit} MB.", "size_bytes")
    if (data.related_entity_type is None) != (data.related_entity_id is None):
        raise _invalid("Give both the related record type and id.", "related_entity_id")
    if data.related_entity_type is None:
        raise _invalid("Say which shipment or claim this file belongs to.", "related_entity_type")
    from gbo_api.modules.logistics import claims, shipments

    if data.related_entity_type == "shipment":
        shipments.get_shipment(session, principal, data.related_entity_id)  # type: ignore[arg-type]
    else:
        claims.get_claim(session, principal, data.related_entity_id)  # type: ignore[arg-type]
    storage_for(settings)  # fail early if storage is not configured

    file_id = uuid.uuid4()
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=settings.upload_url_minutes)
    name = clean_name(data.file_name)
    obj = FileObject(
        id=file_id,
        object_key=f"{data.purpose}/{now:%Y/%m}/{file_id}",
        original_filename=name,
        mime_type=content_type,
        declared_size_bytes=data.size_bytes,
        uploaded_by=principal.employee_id,
        access_classification="confidential",
        purpose=data.purpose,
        status="pending_upload",
        storage_backend="local",
        upload_expires_at=expires,
        related_entity_type=data.related_entity_type,
        related_entity_id=data.related_entity_id,
    )
    session.add(obj)
    session.flush()
    stamp = int(expires.timestamp())
    signature = signing.derive(settings.signing_secret, PURPOSE, f"{file_id}:{stamp}")
    return obj, f"/api/v1/files/{file_id}/content?expires={stamp}&signature={signature}", expires


def receive_upload(
    session: Session,
    settings: DeliverySettings,
    file_id: uuid.UUID,
    expires: int,
    signature: str,
    content_type: str,
    data: bytes,
) -> FileObject:
    if not signing.verify(settings.signing_secret, PURPOSE, f"{file_id}:{expires}", signature):
        raise forbidden("This upload link is not valid.", "UPLOAD_LINK_INVALID")
    if datetime.now(UTC).timestamp() > expires:
        raise forbidden(
            "This upload link has expired. Start the upload again.", "UPLOAD_LINK_EXPIRED"
        )
    obj = session.get(FileObject, file_id, with_for_update=True)
    if obj is None:
        raise not_found("File not found.")
    if obj.status != "pending_upload":
        raise conflict("This file has already been uploaded.", "ALREADY_UPLOADED")
    if len(data) != obj.declared_size_bytes:
        raise _invalid("The file size does not match the size declared.", "size_bytes")
    if content_type.split(";")[0].strip().lower() != obj.mime_type:
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "The file type does not match the upload.")
    if not _sniff_ok(obj.mime_type or "", data):
        obj.status = "rejected"
        session.flush()
        session.commit()
        raise ApiError(
            415, "UNSUPPORTED_MEDIA_TYPE", "The file content is not the type it claims to be."
        )
    storage_for(settings).put(obj.object_key, data)
    obj.file_size_bytes = len(data)
    obj.checksum_sha256 = hashlib.sha256(data).hexdigest()
    obj.status = "uploaded"
    obj.uploaded_at = datetime.now(UTC)
    session.flush()
    audit.record(
        session,
        entity="core.file_objects",
        action="update",
        record_id=obj.id,
        actor_employee_id=obj.uploaded_by,
        new={"status": "uploaded", "size": len(data), "checksum_sha256": obj.checksum_sha256},
    )
    return obj


def uploaded_file(
    session: Session,
    principal: Principal,
    file_id: uuid.UUID,
    purpose: str,
    related: tuple[str, uuid.UUID] | None = None,
) -> FileObject:
    """A file this principal uploaded, finished uploading, for this purpose and record."""
    obj = session.get(FileObject, file_id, with_for_update=True)
    if obj is None or obj.uploaded_by != principal.employee_id:
        raise _invalid("Upload the file first.", "file_id")
    if obj.purpose != purpose:
        raise _invalid("This file was uploaded for something else.", "file_id")
    if obj.status != "uploaded":
        raise _invalid("This file has not finished uploading.", "file_id")
    if related is not None and (obj.related_entity_type, obj.related_entity_id) != related:
        raise _invalid("This file was uploaded for another record.", "file_id")
    return obj


def download(
    session: Session, principal: Principal, settings: DeliverySettings, file_id: uuid.UUID
) -> tuple[FileObject, bytes]:
    obj = session.get(FileObject, file_id)
    permission = READ_PERMISSION.get(obj.purpose) if obj else None
    if obj is None or permission is None or obj.status != "uploaded":
        raise not_found("File not found.")
    if not principal.has_permission(permission):
        raise not_found("File not found.")
    from gbo_api.modules.logistics import claims, shipments

    if obj.related_entity_type == "shipment" and obj.related_entity_id:
        shipments.get_shipment(session, principal, obj.related_entity_id)
    elif obj.related_entity_type == "claim" and obj.related_entity_id:
        claims.get_claim(session, principal, obj.related_entity_id)
    data = storage_for(settings).get(obj.object_key)
    if hashlib.sha256(data).hexdigest() != obj.checksum_sha256:
        raise ApiError(500, "FILE_CORRUPTED", "The stored file failed its checksum.")
    return obj, data


def files_out(session: Session, rows: list[FileObject]) -> dict[uuid.UUID, FileOut]:
    people = docs.people_for(session, *(f.uploaded_by for f in rows))
    return {
        f.id: FileOut(
            id=f.id,
            file_name=f.original_filename,
            content_type=f.mime_type,
            size_bytes=f.file_size_bytes,
            purpose=f.purpose,
            status=f.status,
            scan_status=f.scan_status,
            checksum_sha256=f.checksum_sha256,
            uploaded_by=people.get(f.uploaded_by) if f.uploaded_by else None,
            uploaded_at=f.uploaded_at,
        )
        for f in rows
    }


def intent_audit(session: Session, principal: Principal, obj: FileObject) -> None:
    new: dict[str, Any] = {
        "purpose": obj.purpose,
        "file_name": obj.original_filename,
        "content_type": obj.mime_type,
        "size": obj.declared_size_bytes,
        "related": f"{obj.related_entity_type}:{obj.related_entity_id}",
    }
    audit.record(
        session,
        entity="core.file_objects",
        action="insert",
        record_id=obj.id,
        actor_employee_id=principal.employee_id,
        new=new,
    )
