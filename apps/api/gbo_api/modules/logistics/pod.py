"""Proof of delivery: register an uploaded file, then someone else verifies or rejects it.

The shipment's pod_status is derived: verified if any document is verified, pending if any
awaits a decision, rejected if all were rejected, missing if there are none. The uploader
cannot verify their own document (database constraint ck_pod_documents_not_self).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.files import service as files
from gbo_api.modules.files.models import FileObject
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.logistics import shipments as ship
from gbo_api.modules.logistics.delivery_schemas import PodCreate, PodOut
from gbo_api.modules.logistics.models import PodDocument, Shipment
from gbo_api.modules.sales import documents as docs
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, forbidden, not_found

MANAGE = "logistics.pod.manage"
VERIFY = "logistics.pod.verify"


def recompute(session: Session, s: Shipment) -> None:
    statuses = set(
        session.scalars(
            select(PodDocument.verification_status).where(PodDocument.shipment_id == s.id)
        )
    )
    if "verified" in statuses:
        s.pod_status = "verified"
    elif "pending" in statuses:
        s.pod_status = "pending"
    elif "rejected" in statuses:
        s.pod_status = "rejected"
    else:
        s.pod_status = "missing"


def register(
    session: Session, principal: Principal, shipment_id: uuid.UUID, data: PodCreate
) -> PodDocument:
    s = ship.get_shipment(session, principal, shipment_id, MANAGE, lock=True)
    ship.require_active(s, "take proof of delivery")
    if data.captured_at and data.captured_at > datetime.now(UTC) + ship.FUTURE_SLACK:
        raise ship.validation_error("The capture time cannot be in the future.", "captured_at")
    files.uploaded_file(session, principal, data.file_id, "pod", ("shipment", s.id))
    if session.scalar(select(PodDocument.id).where(PodDocument.file_id == data.file_id)):
        raise conflict("This file is already registered.", "DUPLICATE_FILE")
    pod = PodDocument(
        shipment_id=s.id,
        file_id=data.file_id,
        document_type=data.document_type,
        captured_at=data.captured_at,
        notes=data.notes,
        uploaded_by=principal.employee_id,
        verification_status="pending",
    )
    session.add(pod)
    session.flush()
    old = s.pod_status
    recompute(session, s)
    audit.record(
        session,
        entity="logistics.pod_documents",
        action="insert",
        record_id=pod.id,
        actor_employee_id=principal.employee_id,
        new={"shipment_id": s.id, "file_id": pod.file_id, "type": pod.document_type},
    )
    if s.pod_status != old:
        ship.audit_change(
            session, principal, s, "update", {"pod_status": s.pod_status}, {"pod_status": old}
        )
    return pod


def _load(
    session: Session, principal: Principal, pod_id: uuid.UUID
) -> tuple[PodDocument, Shipment]:
    pod = session.get(PodDocument, pod_id, with_for_update=True)
    if pod is None:
        raise not_found("Proof of delivery not found.")
    s = ship.get_shipment(session, principal, pod.shipment_id, VERIFY, lock=True)
    return pod, s


def decide(
    session: Session,
    principal: Principal,
    pod_id: uuid.UUID,
    verified: bool,
    reason: str | None,
    if_match: str | None,
) -> PodDocument:
    pod, s = _load(session, principal, pod_id)
    check_if_match(if_match, pod.row_version)
    if s.cancelled_at is not None or s.closed_at is not None:
        raise conflict("The shipment is no longer open.", "SHIPMENT_CLOSED")
    if pod.verification_status != "pending":
        raise conflict(f"This document is already {pod.verification_status}.", "INVALID_STATUS")
    if pod.uploaded_by == principal.employee_id:
        raise forbidden(
            "Someone other than the uploader must check proof of delivery.", "SELF_VERIFICATION"
        )
    pod.verification_status = "verified" if verified else "rejected"
    pod.verified_by = principal.employee_id
    pod.verified_at = datetime.now(UTC)
    pod.rejection_reason = None if verified else reason
    session.flush()
    old = s.pod_status
    recompute(session, s)
    audit.record(
        session,
        entity="logistics.pod_documents",
        action="status_change",
        record_id=pod.id,
        actor_employee_id=principal.employee_id,
        old={"verification_status": "pending"},
        new={"verification_status": pod.verification_status},
        reason=reason,
    )
    if s.pod_status != old:
        ship.audit_change(
            session, principal, s, "update", {"pod_status": s.pod_status}, {"pod_status": old}
        )
    return pod


def list_pods(session: Session, s: Shipment) -> list[PodDocument]:
    return list(
        session.scalars(
            select(PodDocument)
            .where(PodDocument.shipment_id == s.id)
            .order_by(PodDocument.uploaded_at.desc())
        )
    )


def pods_out(session: Session, rows: list[PodDocument]) -> list[PodOut]:
    stored = list(
        session.scalars(select(FileObject).where(FileObject.id.in_({p.file_id for p in rows})))
    )
    file_info = files.files_out(session, stored)
    people = docs.people_for(
        session, *(p.uploaded_by for p in rows), *(p.verified_by for p in rows)
    )
    return [
        PodOut(
            id=p.id,
            shipment_id=p.shipment_id,
            file_id=p.file_id,
            document_type=p.document_type,  # type: ignore[arg-type]
            captured_at=p.captured_at,
            notes=p.notes,
            verification_status=p.verification_status,  # type: ignore[arg-type]
            file=file_info.get(p.file_id),
            uploaded_by=people.get(p.uploaded_by) if p.uploaded_by else None,
            uploaded_at=p.uploaded_at,
            verified_by=people.get(p.verified_by) if p.verified_by else None,
            verified_at=p.verified_at,
            rejection_reason=p.rejection_reason,
            version=p.row_version,
        )
        for p in rows
    ]
