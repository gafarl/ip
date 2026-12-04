"""Facilities, batches, stock, receipts, transfers and adjustments (phase 4a).

Spec-defined paths follow OpenAPI v1.0; additions are proposals documented in
docs/api/openapi-changes.md. Stock is changed only by receipts, transfers, approved
adjustments and dispatches; there is no free-form movement endpoint (ADR 0007).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import service as svc
from gbo_api.modules.inventory.schemas import (
    AdjustmentCreate,
    AdjustmentDecision,
    AdjustmentOut,
    AdjustmentPage,
    AdjustmentStatus,
    BatchCreate,
    BatchOut,
    BatchPage,
    BatchQualityIn,
    FacilityCreate,
    FacilityList,
    FacilityOut,
    FacilityPatch,
    MovementPage,
    MovementType,
    QualityStatus,
    ReceiptCreate,
    StockAvailability,
    StockPage,
    StockPosted,
    TransferCreate,
)
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import IdempotencyKeyHeader, OptionalIdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination

router = APIRouter()

Read = Annotated[Principal, Depends(require_permission(svc.READ))]
ManageFacilities = Annotated[
    Principal, Depends(require_permission(svc.FACILITIES, company_wide=True))
]
ManageBatches = Annotated[Principal, Depends(require_permission(svc.BATCHES))]
DecideQuality = Annotated[Principal, Depends(require_permission(svc.QUALITY))]
Receive = Annotated[Principal, Depends(require_permission(svc.RECEIVE))]
Transfer = Annotated[Principal, Depends(require_permission(svc.TRANSFER))]
RequestAdjustment = Annotated[Principal, Depends(require_permission(svc.ADJ_REQUEST))]
ApproveAdjustment = Annotated[Principal, Depends(require_permission(svc.ADJ_APPROVE))]

_VALIDATION: dict[int | str, dict[str, Any]] = {422: {"description": "Validation error."}}


# --- facilities ------------------------------------------------------------------------------
@router.get(
    "/facilities",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=FacilityList,
    summary="List facilities",
)
def list_facilities(session: DbSession, principal: Read) -> FacilityList:
    rows = svc.list_facilities(session, principal, svc.READ)
    return FacilityList(items=[svc.facility_out(f) for f in rows])


@router.post(
    "/facilities",
    tags=["Inventory"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=FacilityOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Create a facility (proposed)",
)
def create_facility(
    body: FacilityCreate, session: DbSession, response: Response, principal: ManageFacilities
) -> FacilityOut:
    facility = svc.create_facility(session, principal, body)
    session.commit()
    response.headers["ETag"] = etag(facility.row_version)
    return svc.facility_out(facility)


@router.patch(
    "/facilities/{facility_id}",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=FacilityOut,
    responses=_ACTION,
    summary="Rename, retype or deactivate a facility (proposed)",
)
def update_facility(
    facility_id: uuid.UUID,
    body: FacilityPatch,
    session: DbSession,
    response: Response,
    principal: ManageFacilities,
    if_match: IfMatchHeader = None,
) -> FacilityOut:
    facility = svc.update_facility(session, principal, facility_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(facility.row_version)
    return svc.facility_out(facility)


# --- batches ---------------------------------------------------------------------------------
@router.get(
    "/batches",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=BatchPage,
    summary="Search batches",
)
def list_batches(
    session: DbSession,
    page: Pagination,
    _: Read,
    product_id: uuid.UUID | None = None,
    status: Annotated[list[QualityStatus] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> BatchPage:
    rows, total = svc.list_batches(
        session, page, q=q, product_id=product_id, status=list(status) if status else None
    )
    return BatchPage(items=svc.batches_out(session, rows), meta=page.meta(total))


@router.post(
    "/batches",
    tags=["Inventory"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=BatchOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Register a batch (proposed); it starts pending quality release",
)
def create_batch(
    body: BatchCreate, session: DbSession, response: Response, principal: ManageBatches
) -> BatchOut:
    batch = svc.create_batch(session, principal, body)
    session.commit()
    response.headers["ETag"] = etag(batch.row_version)
    return svc.batches_out(session, [batch])[0]


@router.get(
    "/batches/{batch_id}",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=BatchOut,
    summary="Get a batch (proposed)",
)
def get_batch(batch_id: uuid.UUID, session: DbSession, response: Response, _: Read) -> BatchOut:
    batch = svc.get_batch(session, batch_id)
    response.headers["ETag"] = etag(batch.row_version)
    return svc.batches_out(session, [batch])[0]


@router.post(
    "/batches/{batch_id}/quality",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=BatchOut,
    responses=_ACTION,
    summary="Release, quarantine or reject a batch (proposed)",
)
def set_batch_quality(
    batch_id: uuid.UUID,
    body: BatchQualityIn,
    session: DbSession,
    response: Response,
    principal: DecideQuality,
    if_match: IfMatchHeader = None,
) -> BatchOut:
    batch = svc.set_quality(session, principal, batch_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(batch.row_version)
    return svc.batches_out(session, [batch])[0]


# --- stock -----------------------------------------------------------------------------------
@router.get(
    "/inventory/availability",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=StockAvailability,
    summary="Get stock availability for a product variant",
)
def get_availability(
    session: DbSession,
    principal: Read,
    product_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    facility_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
) -> StockAvailability:
    return svc.availability(
        session,
        principal,
        product_id=product_id,
        variant_id=variant_id,
        facility_id=facility_id,
        batch_id=batch_id,
    )


@router.get(
    "/inventory/stock",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=StockPage,
    summary="Stock on hand by facility and variant, with batches (proposed)",
)
def list_stock(
    session: DbSession,
    page: Pagination,
    principal: Read,
    facility_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> StockPage:
    rows = svc.stock_rows(
        session,
        principal,
        facility_id=facility_id,
        product_id=product_id,
        variant_id=variant_id,
        q=q,
    )
    return StockPage(
        items=rows[page.offset : page.offset + page.page_size], meta=page.meta(len(rows))
    )


@router.get(
    "/inventory/movements",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=MovementPage,
    summary="The stock ledger (proposed); entries are never changed or deleted",
)
def list_movements(
    session: DbSession,
    page: Pagination,
    principal: Read,
    facility_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    batch_id: uuid.UUID | None = None,
    movement_type: MovementType | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> MovementPage:
    rows, total = svc.list_movements(
        session,
        principal,
        page,
        facility_id=facility_id,
        variant_id=variant_id,
        batch_id=batch_id,
        movement_type=movement_type,
        from_date=from_date,
        to_date=to_date,
    )
    return MovementPage(items=svc.movements_out(session, rows), meta=page.meta(total))


@router.post(
    "/inventory/receipts",
    tags=["Inventory"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=StockPosted,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Receive stock into a facility (proposed)",
)
def receive_stock(
    request: Request,
    body: ReceiptCreate,
    session: DbSession,
    principal: Receive,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        moves = svc.receive(session, principal, body)
        return 201, _out(StockPosted(movements=svc.movements_out(session, moves))), {}

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.post(
    "/inventory/transfers",
    tags=["Inventory"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=StockPosted,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Move stock between facilities (proposed)",
)
def transfer_stock(
    request: Request,
    body: TransferCreate,
    session: DbSession,
    principal: Transfer,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        moves = svc.transfer(session, principal, body)
        return 201, _out(StockPosted(movements=svc.movements_out(session, moves))), {}

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


# --- adjustments -----------------------------------------------------------------------------
@router.get(
    "/inventory/adjustments",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=AdjustmentPage,
    summary="Stock adjustment requests (proposed)",
)
def list_adjustments(
    session: DbSession,
    page: Pagination,
    principal: Read,
    status: Annotated[list[AdjustmentStatus] | None, Query()] = None,
    facility_id: uuid.UUID | None = None,
) -> AdjustmentPage:
    rows, total = svc.list_adjustments(
        session, principal, page, status=list(status) if status else None, facility_id=facility_id
    )
    return AdjustmentPage(items=svc.adjustments_out(session, rows), meta=page.meta(total))


@router.post(
    "/inventory/adjustments",
    tags=["Inventory"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=AdjustmentOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Request a stock adjustment (proposed); someone else must approve it",
)
def request_adjustment(
    request: Request,
    body: AdjustmentCreate,
    session: DbSession,
    principal: RequestAdjustment,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        adj = svc.request_adjustment(session, principal, body)
        return (
            201,
            _out(svc.adjustments_out(session, [adj])[0]),
            {
                "ETag": etag(adj.row_version),
                "Location": f"/api/v1/inventory/adjustments/{adj.id}",
            },
        )

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/inventory/adjustments/{adjustment_id}",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=AdjustmentOut,
    summary="Get a stock adjustment (proposed)",
)
def get_adjustment(
    adjustment_id: uuid.UUID, session: DbSession, response: Response, principal: Read
) -> AdjustmentOut:
    adj = svc.get_adjustment(session, principal, adjustment_id)
    response.headers["ETag"] = etag(adj.row_version)
    return svc.adjustments_out(session, [adj])[0]


@router.post(
    "/inventory/adjustments/{adjustment_id}/decide",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=AdjustmentOut,
    responses={**_ACTION, 403: {"description": "Requester cannot decide their own adjustment."}},
    summary="Approve (posting the movement) or reject an adjustment (proposed)",
)
def decide_adjustment(
    adjustment_id: uuid.UUID,
    body: AdjustmentDecision,
    session: DbSession,
    response: Response,
    principal: ApproveAdjustment,
    if_match: IfMatchHeader = None,
) -> AdjustmentOut:
    adj = svc.decide_adjustment(session, principal, adjustment_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(adj.row_version)
    return svc.adjustments_out(session, [adj])[0]


@router.post(
    "/inventory/adjustments/{adjustment_id}/cancel",
    tags=["Inventory"],
    response_model_exclude_none=True,
    response_model=AdjustmentOut,
    responses=_ACTION,
    summary="Withdraw your own pending adjustment (proposed)",
)
def cancel_adjustment(
    adjustment_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: RequestAdjustment,
    if_match: IfMatchHeader = None,
) -> AdjustmentOut:
    adj = svc.cancel_adjustment(session, principal, adjustment_id, if_match)
    session.commit()
    response.headers["ETag"] = etag(adj.row_version)
    return svc.adjustments_out(session, [adj])[0]
