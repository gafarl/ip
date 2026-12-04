"""Delivery claims (phase 4b). D12 default: GBO-IP records the decision only.

open -> under_review -> approved | rejected; approved -> settled (with the TallyPrime credit
note number, replacement dispatch or other reference); rejected | settled -> closed. A claim
still open or under review can be closed as withdrawn, with a note. The person who raised
a claim cannot decide it. No credit note, refund or stock movement is created here:
credit notes stay in TallyPrime, the book of record.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.files import service as files
from gbo_api.modules.files.models import FileObject
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.logistics import shipments as ship
from gbo_api.modules.logistics.delivery_schemas import (
    ClaimCreate,
    ClaimDecision,
    ClaimHistoryItem,
    ClaimOut,
    ClaimSettle,
)
from gbo_api.modules.logistics.models import (
    ClaimEvidence,
    ClaimStatusChange,
    DeliveryClaim,
    DeliveryConfirmation,
    Dispatch,
    Shipment,
)
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import SalesOrder
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, forbidden, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

RAISE = "logistics.claims.raise"
DECIDE = "logistics.claims.decide"
CURRENCY = "INR"


def claim_filter(session: Session, principal: Principal, permission: str) -> ColumnElement[bool]:
    return DeliveryClaim.shipment_id.in_(
        select(Shipment.id).where(ship.shipment_filter(session, principal, permission))
    )


def get_claim(
    session: Session,
    principal: Principal,
    claim_id: uuid.UUID,
    permission: str = ship.READ,
    *,
    lock: bool = False,
) -> DeliveryClaim:
    query = select(DeliveryClaim).where(
        DeliveryClaim.id == claim_id, claim_filter(session, principal, permission)
    )
    if lock:
        query = query.with_for_update(of=DeliveryClaim)
    claim = session.scalars(query).first()
    if claim is None:
        raise not_found("Claim not found.")
    return claim


def _history(
    session: Session, principal: Principal, c: DeliveryClaim, old: str | None, note: str | None
) -> None:
    session.add(
        ClaimStatusChange(
            claim_id=c.id,
            old_status=old,
            new_status=c.status,
            changed_by=principal.employee_id,
            note=note,
        )
    )
    session.flush()
    audit.record(
        session,
        entity="logistics.delivery_claims",
        action="insert" if old is None else "status_change",
        record_id=c.id,
        actor_employee_id=principal.employee_id,
        old={"status": old} if old else None,
        new={"status": c.status},
        reason=note,
    )


def _currency(amount_currency: str | None) -> None:
    if amount_currency not in (None, CURRENCY):
        raise ship.validation_error("Claims are recorded in INR.", "claimed_amount.currency")


def _attach(
    session: Session, principal: Principal, c: DeliveryClaim, file_ids: list[uuid.UUID]
) -> None:
    for fid in file_ids:
        obj = session.get(FileObject, fid)
        related = (obj.related_entity_type, obj.related_entity_id) if obj is not None else None
        if related not in (("shipment", c.shipment_id), ("claim", c.id)):
            raise ship.validation_error(
                "Upload the evidence for this shipment or claim first.", "evidence_file_ids"
            )
        files.uploaded_file(session, principal, fid, "claim_evidence")
        if session.get(ClaimEvidence, (c.id, fid)) is None:
            if session.scalar(select(ClaimEvidence.claim_id).where(ClaimEvidence.file_id == fid)):
                raise conflict("This file is already evidence on another claim.", "DUPLICATE_FILE")
            session.add(ClaimEvidence(claim_id=c.id, file_id=fid, added_by=principal.employee_id))
    session.flush()


def raise_claim(
    session: Session, principal: Principal, shipment_id: uuid.UUID, data: ClaimCreate
) -> DeliveryClaim:
    s = ship.get_shipment(session, principal, shipment_id, RAISE, lock=True)
    ship.require_active(s, "take a claim")
    if data.claimed_amount is not None:
        _currency(data.claimed_amount.currency)
    if data.confirmation_id is not None:
        conf = session.get(DeliveryConfirmation, data.confirmation_id)
        if conf is None or conf.shipment_id != s.id:
            raise ship.validation_error(
                "That confirmation belongs to another shipment.", "confirmation_id"
            )
    c = DeliveryClaim(
        shipment_id=s.id,
        claim_number=next_document_number(session, "claim", "CL"),
        claim_type=data.claim_type,
        description=data.description,
        claimed_amount=data.claimed_amount.amount.quantize(Decimal("0.01"))
        if data.claimed_amount
        else None,
        currency_code=CURRENCY,
        status="open",
        item_details=data.item_details,
        confirmation_id=data.confirmation_id,
        owner_employee_id=principal.employee_id,
        raised_by=principal.employee_id,
    )
    session.add(c)
    session.flush()
    _attach(session, principal, c, data.evidence_file_ids)
    _history(session, principal, c, None, f"Raised on shipment {s.shipment_number}")
    return c


def add_evidence(
    session: Session, principal: Principal, claim_id: uuid.UUID, file_ids: list[uuid.UUID]
) -> DeliveryClaim:
    c = get_claim(session, principal, claim_id, RAISE, lock=True)
    if c.status == "closed":
        raise conflict("A closed claim cannot take more evidence.", "INVALID_STATUS")
    _attach(session, principal, c, file_ids)
    audit.record(
        session,
        entity="logistics.delivery_claims",
        action="update",
        record_id=c.id,
        actor_employee_id=principal.employee_id,
        new={"evidence_added": [str(f) for f in file_ids]},
    )
    return c


def _move(
    session: Session,
    principal: Principal,
    claim_id: uuid.UUID,
    allowed: tuple[str, ...],
    if_match: str | None,
) -> DeliveryClaim:
    c = get_claim(session, principal, claim_id, DECIDE, lock=True)
    check_if_match(if_match, c.row_version)
    if c.status not in allowed:
        raise conflict(
            f"This claim is {c.status.replace('_', ' ')}; that step is not possible now.",
            "INVALID_STATUS",
        )
    return c


def review(
    session: Session,
    principal: Principal,
    claim_id: uuid.UUID,
    note: str | None,
    if_match: str | None,
) -> DeliveryClaim:
    c = _move(session, principal, claim_id, ("open",), if_match)
    c.status = "under_review"
    _history(session, principal, c, "open", note)
    return c


def decide(
    session: Session,
    principal: Principal,
    claim_id: uuid.UUID,
    data: ClaimDecision,
    if_match: str | None,
) -> DeliveryClaim:
    c = _move(session, principal, claim_id, ("open", "under_review"), if_match)
    if c.raised_by == principal.employee_id:
        raise forbidden(
            "Someone other than the person who raised it must decide a claim.", "SELF_APPROVAL"
        )
    if data.approved_amount is not None:
        _currency(data.approved_amount.currency)
    old = c.status
    c.status = data.decision
    c.resolution_type = data.resolution_type
    c.approved_amount = (
        data.approved_amount.amount.quantize(Decimal("0.01")) if data.approved_amount else None
    )
    c.decision_note = data.note
    c.decided_by = principal.employee_id
    c.decided_at = datetime.now(UTC)
    _history(session, principal, c, old, data.note)
    return c


def settle(
    session: Session,
    principal: Principal,
    claim_id: uuid.UUID,
    data: ClaimSettle,
    if_match: str | None,
) -> DeliveryClaim:
    c = _move(session, principal, claim_id, ("approved",), if_match)
    c.status = "settled"
    c.settlement_reference = data.settlement_reference
    c.settled_by = principal.employee_id
    c.settled_at = datetime.now(UTC)
    _history(
        session, principal, c, "approved", data.note or f"Reference {data.settlement_reference}"
    )
    return c


def close(
    session: Session, principal: Principal, claim_id: uuid.UUID, note: str, if_match: str | None
) -> DeliveryClaim:
    c = _move(
        session, principal, claim_id, ("open", "under_review", "rejected", "settled"), if_match
    )
    old = c.status
    c.status = "closed"
    c.close_note = note
    c.closed_at = datetime.now(UTC)
    _history(session, principal, c, old, note)
    return c


def list_claims(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    status: list[str] | None,
    shipment_id: uuid.UUID | None,
    q: str | None,
) -> tuple[list[DeliveryClaim], int]:
    query = select(DeliveryClaim).where(claim_filter(session, principal, ship.READ))
    if status:
        query = query.where(DeliveryClaim.status.in_(status))
    if shipment_id is not None:
        query = query.where(DeliveryClaim.shipment_id == shipment_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                DeliveryClaim.claim_number.ilike(like),
                DeliveryClaim.description.ilike(like),
                DeliveryClaim.shipment_id.in_(
                    select(Shipment.id)
                    .join(Dispatch, Dispatch.id == Shipment.dispatch_id)
                    .join(SalesOrder, SalesOrder.id == Dispatch.sales_order_id)
                    .join(Organisation, Organisation.id == SalesOrder.organisation_id)
                    .where(
                        or_(
                            Shipment.shipment_number.ilike(like),
                            SalesOrder.order_number.ilike(like),
                            Organisation.legal_name.ilike(like),
                        )
                    )
                ),
            )
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(DeliveryClaim.created_at.desc(), DeliveryClaim.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def claims_out(session: Session, rows: list[DeliveryClaim]) -> list[ClaimOut]:
    if not rows:
        return []
    context = {
        sid: (number, order_number, org_id, org_name)
        for sid, number, order_number, org_id, org_name in session.execute(
            select(
                Shipment.id,
                Shipment.shipment_number,
                SalesOrder.order_number,
                Organisation.id,
                Organisation.legal_name,
            )
            .join(Dispatch, Dispatch.id == Shipment.dispatch_id)
            .join(SalesOrder, SalesOrder.id == Dispatch.sales_order_id)
            .join(Organisation, Organisation.id == SalesOrder.organisation_id)
            .where(Shipment.id.in_({c.shipment_id for c in rows}))
        )
    }
    evidence: dict[uuid.UUID, list[uuid.UUID]] = {c.id: [] for c in rows}
    for claim_id, file_id in session.execute(
        select(ClaimEvidence.claim_id, ClaimEvidence.file_id)
        .where(ClaimEvidence.claim_id.in_(evidence))
        .order_by(ClaimEvidence.added_at)
    ):
        evidence[claim_id].append(file_id)
    stored = list(
        session.scalars(
            select(FileObject).where(FileObject.id.in_({f for v in evidence.values() for f in v}))
        )
    )
    file_info = files.files_out(session, stored)
    people = docs.people_for(
        session,
        *(c.raised_by for c in rows),
        *(c.decided_by for c in rows),
        *(c.settled_by for c in rows),
    )
    out = []
    for c in rows:
        number, order_number, org_id, org_name = context[c.shipment_id]
        out.append(
            ClaimOut(
                id=c.id,
                claim_number=c.claim_number,
                shipment_id=c.shipment_id,
                shipment_number=number,
                order_number=order_number,
                organisation_id=org_id,
                organisation_name=org_name,
                claim_type=c.claim_type,  # type: ignore[arg-type]
                description=c.description,
                claimed_amount=docs.money_out(c.claimed_amount, c.currency_code)
                if c.claimed_amount is not None
                else None,
                item_details=c.item_details,
                evidence_file_ids=evidence[c.id],
                evidence=[file_info[f] for f in evidence[c.id] if f in file_info],
                confirmation_id=c.confirmation_id,
                status=c.status,  # type: ignore[arg-type]
                resolution_type=c.resolution_type,  # type: ignore[arg-type]
                approved_amount=docs.money_out(c.approved_amount, c.currency_code)
                if c.approved_amount is not None
                else None,
                decision_note=c.decision_note,
                decided_by=people.get(c.decided_by) if c.decided_by else None,
                decided_at=c.decided_at,
                settlement_reference=c.settlement_reference,
                settled_by=people.get(c.settled_by) if c.settled_by else None,
                settled_at=c.settled_at,
                close_note=c.close_note,
                closed_at=c.closed_at,
                raised_by=people.get(c.raised_by) if c.raised_by else None,
                created_at=c.created_at,
                updated_at=c.updated_at,
                version=c.row_version,
            )
        )
    return out


def history(session: Session, c: DeliveryClaim) -> list[ClaimHistoryItem]:
    rows = list(
        session.scalars(
            select(ClaimStatusChange)
            .where(ClaimStatusChange.claim_id == c.id)
            .order_by(ClaimStatusChange.changed_at, ClaimStatusChange.id)
        )
    )
    people = docs.people_for(session, *(r.changed_by for r in rows))
    return [
        ClaimHistoryItem(
            old_status=r.old_status,
            new_status=r.new_status,
            changed_by=people.get(r.changed_by) if r.changed_by else None,
            changed_at=r.changed_at,
            reason=r.note,
        )
        for r in rows
    ]
