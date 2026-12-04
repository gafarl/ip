"""Farms, farmer cases and reviewed recommendations (phase 6b, ADR 0011).

`/agronomy/farms`, `/agronomy/cases` and `/agronomy/cases/{id}/recommendations` come from
OpenAPI v1.0 (with the differences in docs/api/openapi-changes.md); the rest are proposals.
"""

from __future__ import annotations

import uuid
from datetime import date
from enum import Enum
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.modules.agronomy import service as svc
from gbo_api.modules.agronomy.schemas import (
    CaseCreate,
    CaseOut,
    CasePage,
    CasePatch,
    CaseStatus,
    FarmCreate,
    FarmOut,
    FarmPage,
    FarmPatch,
    OutcomeRecord,
    RecommendationCreate,
    RecommendationOut,
    RecommendationPage,
    RecommendationPatch,
    ReviewApprove,
    ReviewReject,
    ReviewStatus,
)
from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import OptionalIdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination

router = APIRouter()
TAG: list[str | Enum] = ["Agronomy"]

Read = Annotated[Principal, Depends(require_permission(svc.READ))]
ManageFarms = Annotated[Principal, Depends(require_permission(svc.FARMS, company_wide=True))]
ManageCases = Annotated[Principal, Depends(require_permission(svc.CASES, company_wide=True))]
Write = Annotated[Principal, Depends(require_permission(svc.WRITE, company_wide=True))]
Review = Annotated[Principal, Depends(require_permission(svc.REVIEW, company_wide=True))]

_VALIDATION: dict[int | str, dict[str, Any]] = {422: {"description": "Validation error."}}


def _reco(session: DbSession, recommendation_id: uuid.UUID) -> RecommendationOut:
    return svc.recommendations_out(session, [svc.get_recommendation(session, recommendation_id)])[0]


def _case(session: DbSession, case_id: uuid.UUID) -> CaseOut:
    return svc.cases_out(session, [svc.get_case(session, case_id)], detail=True)[0]


# --- farms -----------------------------------------------------------------------------------
@router.get(
    "/agronomy/farms",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=FarmPage,
    summary="Search farms/orchards",
)
def list_farms(
    session: DbSession,
    page: Pagination,
    _: Read,
    search: Annotated[str | None, Query(alias="q", max_length=200)] = None,
    crop: Annotated[str | None, Query(max_length=200)] = None,
    organisation_id: uuid.UUID | None = None,
) -> FarmPage:
    rows, total = svc.list_farms(
        session, page, q=search, crop=crop, organisation_id=organisation_id
    )
    return FarmPage(items=svc.farms_out(session, rows), meta=page.meta(total))


@router.post(
    "/agronomy/farms",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=FarmOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Register a farm/orchard",
)
def create_farm(
    request: Request,
    body: FarmCreate,
    session: DbSession,
    principal: ManageFarms,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        farm = svc.create_farm(session, principal, body)
        session.flush()
        return 201, _out(svc.farms_out(session, [farm])[0]), {"ETag": etag(farm.row_version)}

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/agronomy/farms/{farm_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=FarmOut,
    summary="Get a farm (proposed)",
)
def get_farm(farm_id: uuid.UUID, session: DbSession, response: Response, _: Read) -> FarmOut:
    farm = svc.get_farm(session, farm_id)
    response.headers["ETag"] = etag(farm.row_version)
    return svc.farms_out(session, [farm])[0]


@router.patch(
    "/agronomy/farms/{farm_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=FarmOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Edit a farm (proposed)",
)
def update_farm(
    farm_id: uuid.UUID,
    body: FarmPatch,
    session: DbSession,
    response: Response,
    principal: ManageFarms,
    if_match: IfMatchHeader = None,
) -> FarmOut:
    farm = svc.update_farm(session, principal, farm_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(farm.row_version)
    return svc.farms_out(session, [farm])[0]


# --- cases -----------------------------------------------------------------------------------
@router.get(
    "/agronomy/cases",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=CasePage,
    summary="Search agronomy support cases",
)
def list_cases(
    session: DbSession,
    page: Pagination,
    _: Read,
    crop: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[list[CaseStatus] | None, Query()] = None,
    assigned_to: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
) -> CasePage:
    rows, total = svc.list_cases(
        session,
        page,
        crop=crop,
        status=list(status) if status else None,
        assigned_to=assigned_to,
        organisation_id=organisation_id,
    )
    return CasePage(items=svc.cases_out(session, rows), meta=page.meta(total))


@router.post(
    "/agronomy/cases",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=CaseOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Create a farmer/agronomy support case",
)
def create_case(
    request: Request,
    body: CaseCreate,
    session: DbSession,
    principal: ManageCases,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        case = svc.create_case(session, principal, body)
        session.flush()
        out = svc.cases_out(session, [case], detail=True)[0]
        return 201, _out(out), {"ETag": etag(case.row_version)}

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/agronomy/cases/{case_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=CaseOut,
    summary="Get a case with its recommendations (proposed)",
)
def get_case(case_id: uuid.UUID, session: DbSession, response: Response, _: Read) -> CaseOut:
    case = svc.get_case(session, case_id)
    response.headers["ETag"] = etag(case.row_version)
    return svc.cases_out(session, [case], detail=True)[0]


@router.patch(
    "/agronomy/cases/{case_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=CaseOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Edit a case, assign it or move its status (proposed)",
)
def update_case(
    case_id: uuid.UUID,
    body: CasePatch,
    session: DbSession,
    response: Response,
    principal: ManageCases,
    if_match: IfMatchHeader = None,
) -> CaseOut:
    case = svc.update_case(session, principal, case_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(case.row_version)
    return svc.cases_out(session, [case], detail=True)[0]


# --- recommendations -------------------------------------------------------------------------
@router.post(
    "/agronomy/cases/{case_id}/recommendations",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Add a recommendation; it always starts pending review",
)
def add_recommendation(
    request: Request,
    case_id: uuid.UUID,
    body: RecommendationCreate,
    session: DbSession,
    principal: Write,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        rec = svc.add_recommendation(session, principal, case_id, body)
        session.flush()
        out = svc.recommendations_out(session, [rec])[0]
        return 201, _out(out), {"ETag": etag(rec.row_version)}

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/agronomy/recommendations",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationPage,
    summary="Review queue and follow-ups (proposed)",
)
def list_recommendations(
    session: DbSession,
    page: Pagination,
    _: Read,
    review_status: Annotated[list[ReviewStatus] | None, Query()] = None,
    case_id: uuid.UUID | None = None,
    follow_up_by: date | None = None,
) -> RecommendationPage:
    rows, total = svc.list_recommendations(
        session,
        page,
        review_status=list(review_status) if review_status else None,
        case_id=case_id,
        follow_up_by=follow_up_by,
    )
    return RecommendationPage(items=svc.recommendations_out(session, rows), meta=page.meta(total))


@router.get(
    "/agronomy/recommendations/{recommendation_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    summary="Get a recommendation (proposed)",
)
def get_recommendation(
    recommendation_id: uuid.UUID, session: DbSession, response: Response, _: Read
) -> RecommendationOut:
    rec = svc.get_recommendation(session, recommendation_id)
    response.headers["ETag"] = etag(rec.row_version)
    return svc.recommendations_out(session, [rec])[0]


@router.patch(
    "/agronomy/recommendations/{recommendation_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Author edits a recommendation that is still pending review (proposed)",
)
def update_recommendation(
    recommendation_id: uuid.UUID,
    body: RecommendationPatch,
    session: DbSession,
    response: Response,
    principal: Write,
    if_match: IfMatchHeader = None,
) -> RecommendationOut:
    rec = svc.update_recommendation(session, principal, recommendation_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(rec.row_version)
    return _reco(session, rec.id)


@router.post(
    "/agronomy/recommendations/{recommendation_id}/approve",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Approve a recommendation written by someone else (proposed)",
)
def approve_recommendation(
    recommendation_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: Review,
    body: ReviewApprove | None = None,
    if_match: IfMatchHeader = None,
) -> RecommendationOut:
    rec = svc.approve_recommendation(
        session, principal, recommendation_id, body or ReviewApprove(), if_match
    )
    session.commit()
    response.headers["ETag"] = etag(rec.row_version)
    return _reco(session, rec.id)


@router.post(
    "/agronomy/recommendations/{recommendation_id}/reject",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Reject a recommendation written by someone else, with a reason (proposed)",
)
def reject_recommendation(
    recommendation_id: uuid.UUID,
    body: ReviewReject,
    session: DbSession,
    response: Response,
    principal: Review,
    if_match: IfMatchHeader = None,
) -> RecommendationOut:
    rec = svc.reject_recommendation(session, principal, recommendation_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(rec.row_version)
    return _reco(session, rec.id)


@router.post(
    "/agronomy/recommendations/{recommendation_id}/outcome",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=RecommendationOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Record the follow-up outcome of an approved recommendation (proposed)",
)
def record_outcome(
    recommendation_id: uuid.UUID,
    body: OutcomeRecord,
    session: DbSession,
    response: Response,
    principal: ManageCases,
    if_match: IfMatchHeader = None,
) -> RecommendationOut:
    rec = svc.record_outcome(session, principal, recommendation_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(rec.row_version)
    return _reco(session, rec.id)
