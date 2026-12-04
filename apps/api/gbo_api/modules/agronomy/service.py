"""Farms, farmer cases and reviewed recommendations (ADR 0011).

The author and reviewer come from the signed-in person, never the request. Every
recommendation starts `pending_review`; only a different person holding the review
permission can approve or reject it.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gbo_api.modules.agronomy.models import Farm, FarmerCase, Recommendation
from gbo_api.modules.agronomy.schemas import (
    CaseCreate,
    CaseOut,
    CasePatch,
    FarmCreate,
    FarmOut,
    FarmPatch,
    OutcomeRecord,
    RecommendationCreate,
    RecommendationItemOut,
    RecommendationOut,
    RecommendationPatch,
    ReviewApprove,
    ReviewReject,
)
from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.models import Employee
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import Product
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

READ = "agronomy.read"
FARMS = "agronomy.farms.manage"
CASES = "agronomy.cases.manage"
WRITE = "agronomy.recommendations.write"
REVIEW = "agronomy.recommendations.review"

# Manual case status moves. `assigned` and `recommendation_given` are set by the system only.
_MOVES: dict[str, frozenset[str]] = {
    "open": frozenset({"investigating", "resolved", "closed"}),
    "assigned": frozenset({"investigating", "resolved", "closed"}),
    "investigating": frozenset({"follow_up", "resolved", "closed"}),
    "recommendation_given": frozenset({"investigating", "follow_up", "resolved", "closed"}),
    "follow_up": frozenset({"investigating", "resolved", "closed"}),
    "resolved": frozenset({"investigating", "closed"}),
    "closed": frozenset(),
}
_FINISHED = ("resolved", "closed")


def _s(value: Any) -> str | None:
    return (
        None
        if value is None
        else f"{value.normalize():f}"
        if hasattr(value, "normalize")
        else str(value)
    )


def _organisation(session: Session, organisation_id: uuid.UUID, field: str) -> Organisation:
    org = session.get(Organisation, organisation_id)
    if org is None:
        raise stock.validation_error("Organisation not found.", field)
    return org


def _assignee(session: Session, employee_id: uuid.UUID) -> Employee:
    employee = session.get(Employee, employee_id)
    if employee is None or employee.employment_status != "active":
        raise stock.validation_error("Assignee must be an active employee.", "assigned_to")
    return employee


# --- farms -----------------------------------------------------------------------------------
def farms_out(session: Session, rows: list[Farm]) -> list[FarmOut]:
    orgs = {
        o.id: o
        for o in session.scalars(
            select(Organisation).where(Organisation.id.in_({f.organisation_id for f in rows}))
        )
    }
    people = docs.people_for(session, *(f.created_by for f in rows))
    return [
        FarmOut(
            id=f.id,
            organisation_id=f.organisation_id,
            organisation_name=orgs[f.organisation_id].display_name
            or orgs[f.organisation_id].legal_name,
            farm_name=f.farm_name,
            primary_crop=f.primary_crop,
            variety=f.variety,
            irrigation_source=f.irrigation_source,
            location_text=f.location_text,
            area=_s(f.area),
            area_uom=f.area_uom,
            latitude=_s(f.latitude),
            longitude=_s(f.longitude),
            attributes=f.attributes,
            created_by=people.get(f.created_by) if f.created_by else None,
            created_at=f.created_at,
            version=f.row_version,
        )
        for f in rows
    ]


def get_farm(session: Session, farm_id: uuid.UUID, *, lock: bool = False) -> Farm:
    farm = session.get(Farm, farm_id, with_for_update=lock or None)
    if farm is None:
        raise not_found("Farm not found.")
    return farm


def list_farms(
    session: Session,
    page: PageParams,
    *,
    q: str | None,
    crop: str | None,
    organisation_id: uuid.UUID | None,
) -> tuple[list[Farm], int]:
    query = select(Farm)
    if q:
        like = f"%{q}%"
        query = query.where(Farm.farm_name.ilike(like) | Farm.location_text.ilike(like))
    if crop:
        query = query.where(func.lower(Farm.primary_crop) == crop.lower())
    if organisation_id:
        query = query.where(Farm.organisation_id == organisation_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Farm.created_at.desc(), Farm.id).offset(page.offset).limit(page.page_size)
    ).all()
    return list(rows), total


def _farm_snapshot(farm: Farm) -> dict[str, Any]:
    return {
        "farm_name": farm.farm_name,
        "primary_crop": farm.primary_crop,
        "variety": farm.variety,
        "irrigation_source": farm.irrigation_source,
        "area": farm.area,
        "area_uom": farm.area_uom,
        "attributes": farm.attributes,
    }


def create_farm(session: Session, principal: Principal, data: FarmCreate) -> Farm:
    _organisation(session, data.organisation_id, "organisation_id")
    farm = Farm(
        **data.model_dump(),
        created_by=principal.employee_id,
    )
    session.add(farm)
    session.flush()
    audit.record(
        session,
        entity="agronomy.farms",
        action="insert",
        record_id=farm.id,
        actor_employee_id=principal.employee_id,
        new=_farm_snapshot(farm),
    )
    return farm


def update_farm(
    session: Session,
    principal: Principal,
    farm_id: uuid.UUID,
    data: FarmPatch,
    if_match: str | None,
) -> Farm:
    farm = get_farm(session, farm_id, lock=True)
    check_if_match(if_match, farm.row_version)
    old = _farm_snapshot(farm)
    for name in data.model_fields_set:
        setattr(farm, name, getattr(data, name))
    if (farm.area is None) != (farm.area_uom is None):
        raise stock.validation_error("Give both area and area_uom, or neither.", "area")
    session.flush()
    audit.record(
        session,
        entity="agronomy.farms",
        action="update",
        record_id=farm.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=_farm_snapshot(farm),
    )
    return farm


# --- recommendations -------------------------------------------------------------------------
def recommendations_out(session: Session, rows: list[Recommendation]) -> list[RecommendationOut]:
    cases = {
        c.id: c
        for c in session.scalars(
            select(FarmerCase).where(FarmerCase.id.in_({r.farmer_case_id for r in rows}))
        )
    }
    people = docs.people_for(
        session,
        *(r.recommended_by for r in rows),
        *(r.reviewed_by for r in rows),
        *(r.outcome_recorded_by for r in rows),
    )

    def who(employee_id: uuid.UUID | None) -> Any:
        return people.get(employee_id) if employee_id else None

    return [
        RecommendationOut(
            id=r.id,
            case_id=r.farmer_case_id,
            case_number=cases[r.farmer_case_id].case_number,
            recommendation_text=r.recommendation_text,
            items=[RecommendationItemOut(**item) for item in r.items],
            safety_notes=r.safety_notes,
            source_references=list(r.source_references),
            ai_generated=r.ai_generated,
            author=who(r.recommended_by),
            created_at=r.recommended_at,
            review_status=r.review_status,  # type: ignore[arg-type]
            reviewed_by=who(r.reviewed_by),
            reviewed_at=r.reviewed_at,
            review_note=r.review_note,
            follow_up_date=r.follow_up_date,
            outcome=r.outcome,  # type: ignore[arg-type]
            outcome_notes=r.outcome_notes,
            outcome_recorded_by=who(r.outcome_recorded_by),
            outcome_recorded_at=r.outcome_recorded_at,
            version=r.row_version,
        )
        for r in rows
    ]


def get_recommendation(
    session: Session, recommendation_id: uuid.UUID, *, lock: bool = False
) -> Recommendation:
    rec = session.get(Recommendation, recommendation_id, with_for_update=lock or None)
    if rec is None:
        raise not_found("Recommendation not found.")
    return rec


def list_recommendations(
    session: Session,
    page: PageParams,
    *,
    review_status: list[str] | None,
    case_id: uuid.UUID | None,
    follow_up_by: date | None,
) -> tuple[list[Recommendation], int]:
    query = select(Recommendation)
    if review_status:
        query = query.where(Recommendation.review_status.in_(review_status))
    if case_id:
        query = query.where(Recommendation.farmer_case_id == case_id)
    if follow_up_by:
        query = query.where(
            Recommendation.follow_up_date <= follow_up_by,
            Recommendation.review_status == "approved",
            Recommendation.outcome.is_(None),
        )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Recommendation.recommended_at, Recommendation.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def _items(session: Session, items: list[Any]) -> list[dict[str, Any]]:
    built = []
    for index, item in enumerate(items):
        data = item.model_dump(mode="json", exclude_none=True)
        if item.product_id is not None:
            product = session.get(Product, item.product_id)
            if product is None:
                raise stock.validation_error("Product not found.", f"items[{index}].product_id")
            data.setdefault("product_name", product.product_name)
        built.append(data)
    return built


def _reco_snapshot(rec: Recommendation) -> dict[str, Any]:
    return {
        "review_status": rec.review_status,
        "recommendation_text": rec.recommendation_text,
        "items": rec.items,
        "safety_notes": rec.safety_notes,
        "source_references": list(rec.source_references),
        "ai_generated": rec.ai_generated,
        "follow_up_date": rec.follow_up_date,
    }


def add_recommendation(
    session: Session, principal: Principal, case_id: uuid.UUID, data: RecommendationCreate
) -> Recommendation:
    case = get_case(session, case_id, lock=True)
    if case.status in _FINISHED:
        raise conflict("The case is already resolved or closed.", "CASE_CLOSED")
    rec = Recommendation(
        farmer_case_id=case.id,
        recommendation_text=data.recommendation_text,
        items=_items(session, data.items),
        safety_notes=data.safety_notes,
        source_references=data.source_references,
        ai_generated=data.ai_generated,
        follow_up_date=data.follow_up_date,
        recommended_by=principal.employee_id,  # server-derived, never from the request
        review_status="pending_review",  # D14: every recommendation is reviewed
    )
    session.add(rec)
    session.flush()
    audit.record(
        session,
        entity="agronomy.case_recommendations",
        action="insert",
        record_id=rec.id,
        actor_employee_id=principal.employee_id,
        new=_reco_snapshot(rec),
    )
    return rec


def update_recommendation(
    session: Session,
    principal: Principal,
    recommendation_id: uuid.UUID,
    data: RecommendationPatch,
    if_match: str | None,
) -> Recommendation:
    rec = get_recommendation(session, recommendation_id, lock=True)
    check_if_match(if_match, rec.row_version)
    if rec.recommended_by != principal.employee_id:
        raise conflict("Only the author can edit a recommendation.", "NOT_AUTHOR")
    if rec.review_status != "pending_review":
        raise conflict(
            "A reviewed recommendation is fixed; write a new one instead.", "INVALID_STATUS"
        )
    old = _reco_snapshot(rec)
    if data.recommendation_text is not None:
        rec.recommendation_text = data.recommendation_text
    if data.items is not None:
        rec.items = _items(session, data.items)
    if "safety_notes" in data.model_fields_set:
        rec.safety_notes = data.safety_notes
    if data.source_references is not None:
        rec.source_references = data.source_references
    if data.ai_generated is not None:
        rec.ai_generated = data.ai_generated
    if "follow_up_date" in data.model_fields_set:
        rec.follow_up_date = data.follow_up_date
    session.flush()
    audit.record(
        session,
        entity="agronomy.case_recommendations",
        action="update",
        record_id=rec.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=_reco_snapshot(rec),
    )
    return rec


def _decide(
    session: Session,
    principal: Principal,
    recommendation_id: uuid.UUID,
    if_match: str | None,
    status: str,
    note: str | None,
) -> Recommendation:
    rec = get_recommendation(session, recommendation_id, lock=True)
    check_if_match(if_match, rec.row_version)
    if rec.review_status != "pending_review":
        raise conflict(f"Recommendation is already {rec.review_status}.", "INVALID_STATUS")
    if rec.recommended_by == principal.employee_id:
        raise conflict("A recommendation cannot be reviewed by its author.", "SELF_REVIEW")
    rec.review_status = status
    rec.reviewed_by = principal.employee_id
    rec.reviewed_at = datetime.now(UTC)
    rec.review_note = note
    case = get_case(session, rec.farmer_case_id, lock=True)
    if status == "approved" and case.status in ("open", "assigned", "investigating"):
        case.status = "recommendation_given"
    session.flush()
    audit.record(
        session,
        entity="agronomy.case_recommendations",
        action="status_change",
        record_id=rec.id,
        actor_employee_id=principal.employee_id,
        old={"review_status": "pending_review"},
        new={"review_status": status},
        reason=note,
    )
    return rec


def approve_recommendation(
    session: Session,
    principal: Principal,
    recommendation_id: uuid.UUID,
    data: ReviewApprove,
    if_match: str | None,
) -> Recommendation:
    return _decide(session, principal, recommendation_id, if_match, "approved", data.note)


def reject_recommendation(
    session: Session,
    principal: Principal,
    recommendation_id: uuid.UUID,
    data: ReviewReject,
    if_match: str | None,
) -> Recommendation:
    return _decide(session, principal, recommendation_id, if_match, "rejected", data.reason)


def record_outcome(
    session: Session,
    principal: Principal,
    recommendation_id: uuid.UUID,
    data: OutcomeRecord,
    if_match: str | None,
) -> Recommendation:
    rec = get_recommendation(session, recommendation_id, lock=True)
    check_if_match(if_match, rec.row_version)
    if rec.review_status != "approved":
        raise conflict("Outcomes are recorded only on approved recommendations.", "NOT_APPROVED")
    old = {"outcome": rec.outcome, "follow_up_date": rec.follow_up_date}
    rec.outcome = data.outcome
    rec.outcome_notes = data.notes
    rec.outcome_recorded_by = principal.employee_id
    rec.outcome_recorded_at = datetime.now(UTC)
    if "follow_up_date" in data.model_fields_set:
        rec.follow_up_date = data.follow_up_date
    session.flush()
    audit.record(
        session,
        entity="agronomy.case_recommendations",
        action="update",
        record_id=rec.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new={"outcome": rec.outcome, "follow_up_date": rec.follow_up_date},
    )
    return rec


# --- cases -----------------------------------------------------------------------------------
def get_case(session: Session, case_id: uuid.UUID, *, lock: bool = False) -> FarmerCase:
    case = session.get(FarmerCase, case_id, with_for_update=lock or None)
    if case is None:
        raise not_found("Case not found.")
    return case


def cases_out(session: Session, rows: list[FarmerCase], *, detail: bool = False) -> list[CaseOut]:
    ids = {c.id for c in rows}
    orgs = {
        o.id: o
        for o in session.scalars(
            select(Organisation).where(Organisation.id.in_({c.organisation_id for c in rows}))
        )
    }
    farms = {
        f.id: f
        for f in session.scalars(
            select(Farm).where(Farm.id.in_({c.farm_id for c in rows if c.farm_id}))
        )
    }
    recs: dict[uuid.UUID, list[Recommendation]] = defaultdict(list)
    for r in session.scalars(
        select(Recommendation)
        .where(Recommendation.farmer_case_id.in_(ids))
        .order_by(Recommendation.recommended_at, Recommendation.id)
    ):
        recs[r.farmer_case_id].append(r)
    people = docs.people_for(
        session, *(c.assigned_employee_id for c in rows), *(c.created_by for c in rows)
    )
    detail_recs = {}
    if detail:
        flat = [r for items in recs.values() for r in items]
        detail_recs = {o.id: o for o in recommendations_out(session, flat)}
    out = []
    for c in rows:
        org = orgs[c.organisation_id]
        mine = recs.get(c.id, [])
        out.append(
            CaseOut(
                id=c.id,
                case_number=c.case_number,
                status=c.status,  # type: ignore[arg-type]
                organisation_id=org.id,
                organisation_name=org.display_name or org.legal_name,
                farm_id=c.farm_id,
                farm_name=farms[c.farm_id].farm_name if c.farm_id else None,
                crop=c.crop,
                variety=c.variety,
                plant_age_years=_s(c.plant_age_years),
                growth_stage=c.growth_stage,
                problem_summary=c.problem_description,
                symptoms=list(c.symptoms),
                severity=c.severity,  # type: ignore[arg-type]
                attributes=c.attributes,
                assigned_to=people.get(c.assigned_employee_id) if c.assigned_employee_id else None,
                created_by=people.get(c.created_by) if c.created_by else None,
                opened_at=c.opened_at,
                resolved_at=c.resolved_at,
                recommendation_count=len(mine),
                pending_review_count=sum(1 for r in mine if r.review_status == "pending_review"),
                recommendations=[detail_recs[r.id] for r in mine] if detail else None,
                version=c.row_version,
            )
        )
    return out


def list_cases(
    session: Session,
    page: PageParams,
    *,
    crop: str | None,
    status: list[str] | None,
    assigned_to: uuid.UUID | None,
    organisation_id: uuid.UUID | None,
) -> tuple[list[FarmerCase], int]:
    query = select(FarmerCase)
    if crop:
        query = query.where(func.lower(FarmerCase.crop) == crop.lower())
    if status:
        query = query.where(FarmerCase.status.in_(status))
    if assigned_to:
        query = query.where(FarmerCase.assigned_employee_id == assigned_to)
    if organisation_id:
        query = query.where(FarmerCase.organisation_id == organisation_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(FarmerCase.opened_at.desc(), FarmerCase.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def _check_farm(session: Session, farm_id: uuid.UUID, organisation_id: uuid.UUID) -> None:
    farm = session.get(Farm, farm_id)
    if farm is None or farm.organisation_id != organisation_id:
        raise stock.validation_error("Farm not found for this organisation.", "farm_id")


def _case_snapshot(case: FarmerCase) -> dict[str, Any]:
    return {
        "status": case.status,
        "crop": case.crop,
        "severity": case.severity,
        "assigned_employee_id": case.assigned_employee_id,
        "attributes": case.attributes,
    }


def create_case(session: Session, principal: Principal, data: CaseCreate) -> FarmerCase:
    _organisation(session, data.organisation_id, "organisation_id")
    if data.farm_id is not None:
        _check_farm(session, data.farm_id, data.organisation_id)
    if data.assigned_to is not None:
        _assignee(session, data.assigned_to)
    case = FarmerCase(
        case_number=next_document_number(session, "agronomy_case", "AG"),
        organisation_id=data.organisation_id,
        farm_id=data.farm_id,
        assigned_employee_id=data.assigned_to,
        crop=data.crop,
        variety=data.variety,
        plant_age_years=data.plant_age_years,
        growth_stage=data.growth_stage,
        problem_description=data.problem_summary,
        symptoms=data.symptoms,
        attributes=data.attributes,
        severity=data.severity,
        status="assigned" if data.assigned_to else "open",
        created_by=principal.employee_id,
    )
    session.add(case)
    session.flush()
    audit.record(
        session,
        entity="agronomy.farmer_cases",
        action="insert",
        record_id=case.id,
        actor_employee_id=principal.employee_id,
        new=_case_snapshot(case),
    )
    return case


def update_case(
    session: Session,
    principal: Principal,
    case_id: uuid.UUID,
    data: CasePatch,
    if_match: str | None,
) -> FarmerCase:
    case = get_case(session, case_id, lock=True)
    check_if_match(if_match, case.row_version)
    if case.status == "closed":
        raise conflict("A closed case cannot be changed.", "CASE_CLOSED")
    old = _case_snapshot(case)
    fields = data.model_fields_set
    for name in ("variety", "plant_age_years", "growth_stage", "severity"):
        if name in fields:
            setattr(case, name, getattr(data, name))
    if data.problem_summary is not None:
        case.problem_description = data.problem_summary
    if data.symptoms is not None:
        case.symptoms = data.symptoms
    if data.attributes is not None:
        case.attributes = data.attributes
    if "assigned_to" in fields:
        if data.assigned_to is not None:
            _assignee(session, data.assigned_to)
        case.assigned_employee_id = data.assigned_to
        if case.status in ("open", "assigned"):
            case.status = "assigned" if data.assigned_to else "open"
    if data.status is not None and data.status != case.status:
        if data.status not in _MOVES[case.status]:
            raise conflict(
                f"A {case.status} case cannot move to {data.status}.", "INVALID_TRANSITION"
            )
        case.status = data.status
        case.resolved_at = datetime.now(UTC) if data.status in _FINISHED else None
    session.flush()
    audit.record(
        session,
        entity="agronomy.farmer_cases",
        action="status_change" if old["status"] != case.status else "update",
        record_id=case.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=_case_snapshot(case),
    )
    return case
