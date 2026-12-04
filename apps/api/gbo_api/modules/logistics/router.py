"""Dispatches (phase 4a). Shipments, delivery confirmation, POD and claims are in delivery_router.

Spec-defined paths follow OpenAPI v1.0; additions are proposals documented in
docs/api/openapi-changes.md.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.logistics import dispatches as svc
from gbo_api.modules.logistics.schemas import (
    DispatchCreate,
    DispatchHistory,
    DispatchOut,
    DispatchPage,
    DispatchPatch,
    DispatchQueue,
    DispatchStatus,
    DispatchStatusIn,
    Fulfilment,
)
from gbo_api.modules.sales import orders as order_svc
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.modules.sales.schemas import ReasonIn
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import IdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination

router = APIRouter()

Read = Annotated[Principal, Depends(require_permission(svc.READ))]
Manage = Annotated[Principal, Depends(require_permission(svc.MANAGE))]
ReadOrders = Annotated[Principal, Depends(require_permission(order_svc.READ))]


def _one(session: DbSession, response: Response, d: Any, *, commit: bool = True) -> DispatchOut:
    if commit:
        session.commit()
    response.headers["ETag"] = etag(d.row_version)
    return svc.dispatches_out(session, [d])[0]


@router.get(
    "/dispatches",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchPage,
    summary="Search dispatches",
)
def list_dispatches(
    session: DbSession,
    page: Pagination,
    principal: Read,
    order_id: uuid.UUID | None = None,
    facility_id: uuid.UUID | None = None,
    status: Annotated[list[DispatchStatus] | None, Query()] = None,
    from_date: date | None = None,
    to_date: date | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> DispatchPage:
    rows, total = svc.list_dispatches(
        session,
        principal,
        page,
        order_id=order_id,
        facility_id=facility_id,
        status=list(status) if status else None,
        from_date=from_date,
        to_date=to_date,
        q=q,
    )
    return DispatchPage(items=svc.dispatches_out(session, rows), meta=page.meta(total))


@router.post(
    "/dispatches",
    tags=["Logistics"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=DispatchOut,
    responses={**_CONFLICT, 422: {"description": "Validation error."}},
    summary="Create a dispatch; reserves the stock",
)
def create_dispatch(
    request: Request,
    body: DispatchCreate,
    session: DbSession,
    principal: Manage,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        d = svc.create_dispatch(session, principal, body)
        return (
            201,
            _out(svc.dispatches_out(session, [d])[0]),
            {"ETag": etag(d.row_version), "Location": f"/api/v1/dispatches/{d.id}"},
        )

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.get(
    "/dispatches/{dispatch_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchOut,
    summary="Get a dispatch",
)
def get_dispatch(
    dispatch_id: uuid.UUID, session: DbSession, response: Response, principal: Read
) -> DispatchOut:
    return _one(session, response, svc.get_dispatch(session, principal, dispatch_id), commit=False)


@router.patch(
    "/dispatches/{dispatch_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchOut,
    responses=_ACTION,
    summary="Update date, invoice reference, e-way bill or notes (proposed)",
)
def update_dispatch(
    dispatch_id: uuid.UUID,
    body: DispatchPatch,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> DispatchOut:
    return _one(
        session, response, svc.update_dispatch(session, principal, dispatch_id, body, if_match)
    )


@router.post(
    "/dispatches/{dispatch_id}/status",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchOut,
    responses=_ACTION,
    summary="Move a dispatch forward; 'dispatched' issues the stock (proposed)",
)
def advance_dispatch(
    dispatch_id: uuid.UUID,
    body: DispatchStatusIn,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> DispatchOut:
    return _one(
        session, response, svc.advance(session, principal, dispatch_id, body.status, if_match)
    )


@router.post(
    "/dispatches/{dispatch_id}/cancel",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchOut,
    responses=_ACTION,
    summary="Cancel a dispatch that has not left; releases its reservations (proposed)",
)
def cancel_dispatch(
    dispatch_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> DispatchOut:
    d = svc.cancel_dispatch(session, principal, dispatch_id, body.reason, if_match)
    return _one(session, response, d)


@router.get(
    "/dispatches/{dispatch_id}/status-history",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchHistory,
    summary="Dispatch status history (proposed)",
)
def dispatch_history(
    dispatch_id: uuid.UUID, session: DbSession, principal: Read
) -> DispatchHistory:
    d = svc.get_dispatch(session, principal, dispatch_id)
    return DispatchHistory(items=svc.status_history(session, d))


@router.get(
    "/sales-orders/{order_id}/fulfilment",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=Fulfilment,
    summary="Ordered, in open dispatches, dispatched and remaining per line (proposed)",
)
def order_fulfilment(order_id: uuid.UUID, session: DbSession, principal: ReadOrders) -> Fulfilment:
    order = order_svc.get_order(session, principal, order_id)
    return svc.fulfilment(session, order)


@router.get(
    "/dispatch-queue",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=DispatchQueue,
    summary="Confirmed, part-fulfilled and held orders with quantity left to dispatch (proposed)",
)
def dispatch_queue(
    session: DbSession,
    page: Pagination,
    _: Manage,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> DispatchQueue:
    orders, total = svc.dispatch_queue(session, page, q)
    return DispatchQueue(items=[svc.fulfilment(session, o) for o in orders], meta=page.meta(total))
