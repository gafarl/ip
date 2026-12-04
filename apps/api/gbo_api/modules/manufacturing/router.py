"""BOMs, production orders and QC (phase 6a, ADR 0010).

`/manufacturing/production-orders` and its `/complete` come from OpenAPI v1.0 (with the
differences listed in docs/api/openapi-changes.md); the rest are proposals.
"""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.manufacturing import service as svc
from gbo_api.modules.manufacturing.schemas import (
    BomCreate,
    BomOut,
    BomPage,
    BomPatch,
    BomRetire,
    BomStatus,
    Genealogy,
    MaterialIssueCreate,
    ProductionCancel,
    ProductionCompletion,
    ProductionOrderCreate,
    ProductionOrderOut,
    ProductionOrderPage,
    ProductionStatus,
    QcSummary,
    QcTestCreate,
    QcTestOut,
)
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import IdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination

router = APIRouter()
TAG: list[str | Enum] = ["Manufacturing"]

Read = Annotated[Principal, Depends(require_permission(svc.READ))]
ManageBoms = Annotated[Principal, Depends(require_permission(svc.BOM_MANAGE, company_wide=True))]
ApproveBoms = Annotated[Principal, Depends(require_permission(svc.BOM_APPROVE, company_wide=True))]
Produce = Annotated[Principal, Depends(require_permission(svc.PRODUCTION))]
RecordQc = Annotated[Principal, Depends(require_permission(svc.QC_RECORD))]

_VALIDATION: dict[int | str, dict[str, Any]] = {422: {"description": "Validation error."}}


def _order(session: DbSession, order_id: uuid.UUID, principal: Principal) -> ProductionOrderOut:
    order = svc.get_order(session, principal, order_id)
    return svc.orders_out(session, [order], detail=True)[0]


# --- BOMs ------------------------------------------------------------------------------------
@router.get(
    "/manufacturing/boms",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=BomPage,
    summary="Search BOMs (proposed)",
)
def list_boms(
    session: DbSession,
    page: Pagination,
    _: Read,
    variant_id: uuid.UUID | None = None,
    status: Annotated[list[BomStatus] | None, Query()] = None,
) -> BomPage:
    rows, total = svc.list_boms(
        session, page, variant_id=variant_id, status=list(status) if status else None
    )
    return BomPage(items=svc.boms_out(session, rows), meta=page.meta(total))


@router.post(
    "/manufacturing/boms",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=BomOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Create a draft BOM (proposed)",
)
def create_bom(
    body: BomCreate, session: DbSession, response: Response, principal: ManageBoms
) -> BomOut:
    bom = svc.create_bom(session, principal, body)
    session.commit()
    response.headers["ETag"] = etag(bom.row_version)
    return svc.boms_out(session, [bom])[0]


@router.get(
    "/manufacturing/boms/{bom_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=BomOut,
    summary="Get a BOM (proposed)",
)
def get_bom(bom_id: uuid.UUID, session: DbSession, response: Response, _: Read) -> BomOut:
    bom = svc.get_bom(session, bom_id)
    response.headers["ETag"] = etag(bom.row_version)
    return svc.boms_out(session, [bom])[0]


@router.patch(
    "/manufacturing/boms/{bom_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=BomOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Edit a draft BOM (proposed)",
)
def update_bom(
    bom_id: uuid.UUID,
    body: BomPatch,
    session: DbSession,
    response: Response,
    principal: ManageBoms,
    if_match: IfMatchHeader = None,
) -> BomOut:
    bom = svc.update_bom(session, principal, bom_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(bom.row_version)
    return svc.boms_out(session, [bom])[0]


@router.post(
    "/manufacturing/boms/{bom_id}/approve",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=BomOut,
    responses=_ACTION,
    summary="Approve a BOM written by someone else (proposed)",
)
def approve_bom(
    bom_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: ApproveBoms,
    if_match: IfMatchHeader = None,
) -> BomOut:
    bom = svc.approve_bom(session, principal, bom_id, if_match)
    session.commit()
    response.headers["ETag"] = etag(bom.row_version)
    return svc.boms_out(session, [bom])[0]


@router.post(
    "/manufacturing/boms/{bom_id}/retire",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=BomOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Retire an approved BOM (proposed)",
)
def retire_bom(
    bom_id: uuid.UUID,
    body: BomRetire,
    session: DbSession,
    response: Response,
    principal: ManageBoms,
    if_match: IfMatchHeader = None,
) -> BomOut:
    bom = svc.retire_bom(session, principal, bom_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(bom.row_version)
    return svc.boms_out(session, [bom])[0]


# --- production orders -----------------------------------------------------------------------
@router.get(
    "/manufacturing/production-orders",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderPage,
    summary="Search production orders",
)
def list_orders(
    session: DbSession,
    page: Pagination,
    principal: Read,
    facility_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    status: Annotated[list[ProductionStatus] | None, Query()] = None,
) -> ProductionOrderPage:
    rows, total = svc.list_orders(
        session,
        principal,
        page,
        facility_id=facility_id,
        status=list(status) if status else None,
        variant_id=variant_id,
    )
    return ProductionOrderPage(items=svc.orders_out(session, rows), meta=page.meta(total))


@router.post(
    "/manufacturing/production-orders",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Create a production order from an approved BOM",
)
def create_order(
    body: ProductionOrderCreate, session: DbSession, response: Response, principal: Produce
) -> ProductionOrderOut:
    order = svc.create_order(session, principal, body)
    session.commit()
    response.headers["ETag"] = etag(order.row_version)
    return _order(session, order.id, principal)


@router.get(
    "/manufacturing/production-orders/{order_id}",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    summary="Get a production order with required and issued materials (proposed)",
)
def get_order(
    order_id: uuid.UUID, session: DbSession, response: Response, principal: Read
) -> ProductionOrderOut:
    order = svc.get_order(session, principal, order_id)
    response.headers["ETag"] = etag(order.row_version)
    return svc.orders_out(session, [order], detail=True)[0]


@router.post(
    "/manufacturing/production-orders/{order_id}/release",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    responses=_ACTION,
    summary="Release a planned production order (proposed)",
)
def release_order(
    order_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: Produce,
    if_match: IfMatchHeader = None,
) -> ProductionOrderOut:
    order = svc.release_order(session, principal, order_id, if_match)
    session.commit()
    response.headers["ETag"] = etag(order.row_version)
    return _order(session, order.id, principal)


@router.post(
    "/manufacturing/production-orders/{order_id}/cancel",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    responses={**_ACTION, **_VALIDATION},
    summary="Cancel a planned or released order (proposed)",
)
def cancel_order(
    order_id: uuid.UUID,
    body: ProductionCancel,
    session: DbSession,
    response: Response,
    principal: Produce,
    if_match: IfMatchHeader = None,
) -> ProductionOrderOut:
    order = svc.cancel_order(session, principal, order_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(order.row_version)
    return _order(session, order.id, principal)


@router.post(
    "/manufacturing/production-orders/{order_id}/issue-materials",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Issue BOM materials from stock to the order (proposed)",
)
def issue_materials(
    request: Request,
    order_id: uuid.UUID,
    body: MaterialIssueCreate,
    session: DbSession,
    principal: Produce,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        order = svc.issue_materials(session, principal, order_id, body)
        session.flush()
        return 200, _out(svc.orders_out(session, [order], detail=True)[0]), {}

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.post(
    "/manufacturing/production-orders/{order_id}/complete",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=ProductionOrderOut,
    responses={**_CONFLICT, **_VALIDATION},
    summary="Complete production and create the output batch (pending quality release)",
)
def complete_order(
    request: Request,
    order_id: uuid.UUID,
    body: ProductionCompletion,
    session: DbSession,
    principal: Produce,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        order = svc.complete_order(session, principal, order_id, body)
        session.flush()
        return 200, _out(svc.orders_out(session, [order], detail=True)[0]), {}

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


# --- QC and genealogy ------------------------------------------------------------------------
@router.get(
    "/batches/{batch_id}/qc-tests",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=QcSummary,
    summary="QC tests for a batch and whether it is ready for release (proposed)",
)
def get_qc(batch_id: uuid.UUID, session: DbSession, _: Read) -> QcSummary:
    return svc.qc_summary(session, batch_id)


@router.post(
    "/batches/{batch_id}/qc-tests",
    tags=TAG,
    status_code=201,
    response_model_exclude_none=True,
    response_model=QcTestOut,
    responses=_VALIDATION,
    summary="Record a QC test result (proposed); corrections are new tests",
)
def record_qc(
    batch_id: uuid.UUID, body: QcTestCreate, session: DbSession, principal: RecordQc
) -> QcTestOut:
    test = svc.record_test(session, principal, batch_id, body)
    session.commit()
    summary = svc.qc_summary(session, batch_id)
    return next(t for t in summary.tests if t.id == test.id)


@router.get(
    "/batches/{batch_id}/genealogy",
    tags=TAG,
    response_model_exclude_none=True,
    response_model=Genealogy,
    summary="Which inputs made a batch and which orders used it (proposed)",
)
def get_genealogy(batch_id: uuid.UUID, session: DbSession, _: Read) -> Genealogy:
    return svc.genealogy(session, batch_id)
