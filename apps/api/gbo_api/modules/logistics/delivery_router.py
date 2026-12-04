"""Shipments, tracking, issues, customer notification and confirmation, POD and claims (4b).

Spec-defined paths follow OpenAPI v1.0; additions are proposals documented in
docs/api/openapi-changes.md.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.config import DeliverySettings
from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.logistics import claims as claim_svc
from gbo_api.modules.logistics import delivery
from gbo_api.modules.logistics import pod as pod_svc
from gbo_api.modules.logistics import shipments as svc
from gbo_api.modules.logistics.delivery_schemas import (
    Attention,
    ClaimCreate,
    ClaimDecision,
    ClaimEvidenceIn,
    ClaimHistory,
    ClaimOut,
    ClaimPage,
    ClaimSettle,
    ClaimStatus,
    CloseIn,
    ConfirmationRequestCreate,
    ConfirmationRequestResult,
    DeliveryConfirmationList,
    DeliveryConfirmationOut,
    LogisticsIssueCreate,
    LogisticsIssueList,
    LogisticsIssueOut,
    LogisticsIssuePatch,
    NotificationAccepted,
    NotificationList,
    PodCreate,
    PodList,
    PodOut,
    PublicConfirmationSubmit,
    PublicConfirmationView,
    ShipmentCreate,
    ShipmentNotificationRequest,
    ShipmentOut,
    ShipmentPage,
    ShipmentPatch,
    StaffConfirmationCreate,
    TrackingEventCreate,
    TrackingEventOut,
    TransportStatus,
)
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.modules.sales.schemas import ReasonIn
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import IdempotencyKeyHeader, OptionalIdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination
from gbo_api.shared.ratelimit import RateLimiter, client_key

router = APIRouter()
public_router = APIRouter()

Read = Annotated[Principal, Depends(require_permission(svc.READ))]
Manage = Annotated[Principal, Depends(require_permission(svc.MANAGE))]
Notify = Annotated[Principal, Depends(require_permission(delivery.NOTIFY))]
PodManage = Annotated[Principal, Depends(require_permission(pod_svc.MANAGE))]
PodVerify = Annotated[Principal, Depends(require_permission(pod_svc.VERIFY))]
ClaimRaise = Annotated[Principal, Depends(require_permission(claim_svc.RAISE))]
ClaimDecide = Annotated[Principal, Depends(require_permission(claim_svc.DECIDE))]


def _settings(request: Request) -> DeliverySettings:
    return request.app.state.settings  # type: ignore[no-any-return]


Settings = Annotated[DeliverySettings, Depends(_settings)]


def _shipment(
    session: DbSession, response: Response, s: Any, *, commit: bool = True
) -> ShipmentOut:
    if commit:
        session.commit()
    response.headers["ETag"] = etag(s.row_version)
    return svc.shipments_out(session, [s])[0]


def _created(body: Any, version: int, location: str) -> tuple[int, Any, dict[str, str]]:
    return 201, _out(body), {"ETag": etag(version), "Location": f"/api/v1{location}"}


# --- shipments --------------------------------------------------------------------------------
@router.post(
    "/dispatches/{dispatch_id}/shipments",
    tags=["Logistics"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    responses={**_CONFLICT, 422: {"description": "Validation error."}},
    summary="Register shipment and transporter details",
)
def create_shipment(
    dispatch_id: uuid.UUID,
    request: Request,
    body: ShipmentCreate,
    session: DbSession,
    principal: Manage,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        s = svc.create_shipment(session, principal, dispatch_id, body)
        return _created(svc.shipments_out(session, [s])[0], s.row_version, f"/shipments/{s.id}")

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.get(
    "/shipments",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ShipmentPage,
    summary="Shipment board with attention filters (proposed)",
)
def list_shipments(
    session: DbSession,
    page: Pagination,
    principal: Read,
    status: Annotated[list[TransportStatus] | None, Query()] = None,
    attention: Annotated[list[Attention] | None, Query()] = None,
    state: Annotated[str | None, Query(pattern="^(open|closed|all)$")] = "open",
    order_id: uuid.UUID | None = None,
    dispatch_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> ShipmentPage:
    rows, total = svc.list_shipments(
        session,
        principal,
        page,
        status=list(status) if status else None,
        attention_flags=list(attention) if attention else None,
        state=state,
        order_id=order_id,
        dispatch_id=dispatch_id,
        q=q,
    )
    return ShipmentPage(items=svc.shipments_out(session, rows), meta=page.meta(total))


@router.get(
    "/shipments/{shipment_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    summary="Get shipment status and event timeline",
)
def get_shipment(
    shipment_id: uuid.UUID, session: DbSession, response: Response, principal: Read
) -> ShipmentOut:
    s = svc.get_shipment(session, principal, shipment_id)
    return _shipment(session, response, s, commit=False)


@router.patch(
    "/shipments/{shipment_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    responses=_ACTION,
    summary="Update transporter, vehicle, LR, expected delivery or notes (proposed)",
)
def update_shipment(
    shipment_id: uuid.UUID,
    body: ShipmentPatch,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> ShipmentOut:
    s = svc.update_shipment(session, principal, shipment_id, body, if_match)
    return _shipment(session, response, s)


@router.post(
    "/shipments/{shipment_id}/tracking-events",
    tags=["Logistics"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=TrackingEventOut,
    responses=_CONFLICT,
    summary="Add manual shipment tracking event",
)
def add_tracking_event(
    shipment_id: uuid.UUID,
    request: Request,
    body: TrackingEventCreate,
    session: DbSession,
    principal: Manage,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        s, event = svc.add_tracking_event(session, principal, shipment_id, body)
        out = next(e for e in svc.events_out(session, {s.id})[s.id] if e.id == event.id)
        return _created(out, s.row_version, f"/shipments/{s.id}")

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.post(
    "/shipments/{shipment_id}/cancel",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    responses=_ACTION,
    summary="Cancel a shipment entered by mistake (proposed)",
)
def cancel_shipment(
    shipment_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> ShipmentOut:
    s = svc.cancel_shipment(session, principal, shipment_id, body.reason, if_match)
    return _shipment(session, response, s)


@router.post(
    "/shipments/{shipment_id}/close",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    responses=_ACTION,
    summary="Close a delivered or returned shipment (proposed)",
)
def close_shipment(
    shipment_id: uuid.UUID,
    body: CloseIn,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> ShipmentOut:
    s = svc.close_shipment(session, principal, shipment_id, body.note, if_match)
    return _shipment(session, response, s)


# --- issues -----------------------------------------------------------------------------------
@router.post(
    "/shipments/{shipment_id}/issues",
    tags=["Logistics"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=LogisticsIssueOut,
    summary="Report logistics hurdle, shortage, damage or delay",
)
def create_issue(
    shipment_id: uuid.UUID,
    request: Request,
    body: LogisticsIssueCreate,
    session: DbSession,
    principal: Manage,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        issue = svc.create_issue(session, principal, shipment_id, body)
        return _created(
            svc.issues_out(session, [issue])[0],
            issue.row_version,
            f"/shipments/{shipment_id}/issues",
        )

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/shipments/{shipment_id}/issues",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=LogisticsIssueList,
    summary="Issues on a shipment (proposed)",
)
def list_issues(shipment_id: uuid.UUID, session: DbSession, principal: Read) -> LogisticsIssueList:
    s = svc.get_shipment(session, principal, shipment_id)
    return LogisticsIssueList(items=svc.issues_out(session, svc.list_issues(session, s.id)))


@router.patch(
    "/logistics-issues/{issue_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=LogisticsIssueOut,
    responses=_ACTION,
    summary="Update an issue's status, severity or resolution (proposed)",
)
def update_issue(
    issue_id: uuid.UUID,
    body: LogisticsIssuePatch,
    session: DbSession,
    response: Response,
    principal: Manage,
    if_match: IfMatchHeader = None,
) -> LogisticsIssueOut:
    issue = svc.update_issue(session, principal, issue_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(issue.row_version)
    return svc.issues_out(session, [issue])[0]


# --- customer notification and confirmation ---------------------------------------------------
@router.post(
    "/shipments/{shipment_id}/notify-customer",
    tags=["Logistics"],
    status_code=202,
    response_model=NotificationAccepted,
    responses={**_CONFLICT, 503: {"description": "WhatsApp is not configured."}},
    summary="Send dispatch/shipment notification to customer",
)
def notify_customer(
    shipment_id: uuid.UUID,
    request: Request,
    body: ShipmentNotificationRequest,
    session: DbSession,
    principal: Notify,
    settings: Settings,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        accepted = delivery.notify_customer(session, principal, settings, shipment_id, body)
        return 202, _out(accepted), {}

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.post(
    "/shipments/{shipment_id}/delivery-confirmation",
    tags=["Customer Confirmation"],
    status_code=202,
    response_model_exclude_none=True,
    response_model=ConfirmationRequestResult,
    responses={**_CONFLICT, 503: {"description": "WhatsApp is not configured."}},
    summary="Create customer delivery-confirmation request",
)
def request_confirmation(
    shipment_id: uuid.UUID,
    request: Request,
    body: ConfirmationRequestCreate,
    session: DbSession,
    principal: Notify,
    settings: Settings,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        result = delivery.request_confirmation(session, principal, settings, shipment_id, body)
        # The preview link is a credential: never store it in the idempotency record.
        return 202, _out(result.model_copy(update={"preview_url": None})), {}

    response = _idem(request, session, principal, idempotency_key, body, operation, required=True)
    if response.status_code == 202 and not settings.is_protected_env:
        # Development/test only: re-derive the link from the request id for local testing.
        data = json.loads(bytes(response.body))
        data["preview_url"] = delivery.link_for(settings, uuid.UUID(data["request_id"]))
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        return JSONResponse(data, status_code=202, headers=headers)
    return response


@router.post(
    "/shipments/{shipment_id}/delivery-confirmation/revoke",
    tags=["Customer Confirmation"],
    response_model_exclude_none=True,
    response_model=ShipmentOut,
    responses=_ACTION,
    summary="Revoke the live confirmation link (proposed)",
)
def revoke_link(
    shipment_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: Notify,
    if_match: IfMatchHeader = None,
) -> ShipmentOut:
    s = delivery.revoke_link(session, principal, shipment_id, body.reason, if_match)
    return _shipment(session, response, s)


@router.post(
    "/shipments/{shipment_id}/delivery-confirmations",
    tags=["Customer Confirmation"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=DeliveryConfirmationOut,
    responses=_CONFLICT,
    summary="Record a confirmation the customer gave by phone or in person (proposed)",
)
def record_confirmation(
    shipment_id: uuid.UUID,
    request: Request,
    body: StaffConfirmationCreate,
    session: DbSession,
    principal: Manage,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        c = delivery.record_by_staff(session, principal, shipment_id, body)
        s = svc.get_shipment(session, principal, shipment_id)
        out = delivery.confirmations_out(session, s, [c])[0]
        return _created(out, s.row_version, f"/shipments/{shipment_id}")

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.get(
    "/shipments/{shipment_id}/delivery-confirmations",
    tags=["Customer Confirmation"],
    response_model_exclude_none=True,
    response_model=DeliveryConfirmationList,
    summary="Confirmations received for a shipment (proposed)",
)
def list_confirmations(
    shipment_id: uuid.UUID, session: DbSession, principal: Read
) -> DeliveryConfirmationList:
    s = svc.get_shipment(session, principal, shipment_id)
    rows = delivery.list_confirmations(session, s)
    return DeliveryConfirmationList(items=delivery.confirmations_out(session, s, rows))


@router.get(
    "/shipments/{shipment_id}/notifications",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=NotificationList,
    summary="WhatsApp messages queued or sent for a shipment (proposed)",
)
def list_notifications(
    shipment_id: uuid.UUID, session: DbSession, principal: Read
) -> NotificationList:
    s = svc.get_shipment(session, principal, shipment_id)
    return NotificationList(items=delivery.list_notifications(session, s))


# --- POD --------------------------------------------------------------------------------------
@router.post(
    "/shipments/{shipment_id}/pod",
    tags=["Files"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=PodOut,
    responses=_CONFLICT,
    summary="Register proof of delivery",
)
def register_pod(
    shipment_id: uuid.UUID,
    request: Request,
    body: PodCreate,
    session: DbSession,
    principal: PodManage,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        p = pod_svc.register(session, principal, shipment_id, body)
        return _created(
            pod_svc.pods_out(session, [p])[0], p.row_version, f"/shipments/{shipment_id}/pod"
        )

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/shipments/{shipment_id}/pod",
    tags=["Files"],
    response_model_exclude_none=True,
    response_model=PodList,
    summary="Proof-of-delivery documents for a shipment (proposed)",
)
def list_pods(shipment_id: uuid.UUID, session: DbSession, principal: Read) -> PodList:
    s = svc.get_shipment(session, principal, shipment_id)
    return PodList(items=pod_svc.pods_out(session, pod_svc.list_pods(session, s)))


def _pod_decision(
    pod_id: uuid.UUID,
    verified: bool,
    reason: str | None,
    session: DbSession,
    response: Response,
    principal: Principal,
    if_match: str | None,
) -> PodOut:
    p = pod_svc.decide(session, principal, pod_id, verified, reason, if_match)
    session.commit()
    response.headers["ETag"] = etag(p.row_version)
    return pod_svc.pods_out(session, [p])[0]


@router.post(
    "/pod/{pod_id}/verify",
    tags=["Files"],
    response_model_exclude_none=True,
    response_model=PodOut,
    responses=_ACTION,
    summary="Verify proof of delivery; not by its uploader (proposed)",
)
def verify_pod(
    pod_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: PodVerify,
    if_match: IfMatchHeader = None,
) -> PodOut:
    return _pod_decision(pod_id, True, None, session, response, principal, if_match)


@router.post(
    "/pod/{pod_id}/reject",
    tags=["Files"],
    response_model_exclude_none=True,
    response_model=PodOut,
    responses=_ACTION,
    summary="Reject proof of delivery with a reason (proposed)",
)
def reject_pod(
    pod_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: PodVerify,
    if_match: IfMatchHeader = None,
) -> PodOut:
    return _pod_decision(pod_id, False, body.reason, session, response, principal, if_match)


# --- claims -----------------------------------------------------------------------------------
def _claim(session: DbSession, response: Response, c: Any) -> ClaimOut:
    session.commit()
    response.headers["ETag"] = etag(c.row_version)
    return claim_svc.claims_out(session, [c])[0]


@router.post(
    "/shipments/{shipment_id}/claims",
    tags=["Logistics"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_CONFLICT,
    summary="Raise customer delivery claim",
)
def raise_claim(
    shipment_id: uuid.UUID,
    request: Request,
    body: ClaimCreate,
    session: DbSession,
    principal: ClaimRaise,
    idempotency_key: IdempotencyKeyHeader,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        c = claim_svc.raise_claim(session, principal, shipment_id, body)
        return _created(claim_svc.claims_out(session, [c])[0], c.row_version, f"/claims/{c.id}")

    return _idem(request, session, principal, idempotency_key, body, operation, required=True)


@router.get(
    "/claims",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimPage,
    summary="Search delivery claims (proposed)",
)
def list_claims(
    session: DbSession,
    page: Pagination,
    principal: Read,
    status: Annotated[list[ClaimStatus] | None, Query()] = None,
    shipment_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> ClaimPage:
    rows, total = claim_svc.list_claims(
        session,
        principal,
        page,
        status=list(status) if status else None,
        shipment_id=shipment_id,
        q=q,
    )
    return ClaimPage(items=claim_svc.claims_out(session, rows), meta=page.meta(total))


@router.get(
    "/claims/{claim_id}",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    summary="Get a delivery claim (proposed)",
)
def get_claim(
    claim_id: uuid.UUID, session: DbSession, response: Response, principal: Read
) -> ClaimOut:
    c = claim_svc.get_claim(session, principal, claim_id)
    response.headers["ETag"] = etag(c.row_version)
    return claim_svc.claims_out(session, [c])[0]


@router.get(
    "/claims/{claim_id}/status-history",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimHistory,
    summary="Claim status history (proposed)",
)
def claim_history(claim_id: uuid.UUID, session: DbSession, principal: Read) -> ClaimHistory:
    c = claim_svc.get_claim(session, principal, claim_id)
    return ClaimHistory(items=claim_svc.history(session, c))


@router.post(
    "/claims/{claim_id}/evidence",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_CONFLICT,
    summary="Attach uploaded evidence to a claim (proposed)",
)
def add_claim_evidence(
    claim_id: uuid.UUID,
    body: ClaimEvidenceIn,
    session: DbSession,
    response: Response,
    principal: ClaimRaise,
) -> ClaimOut:
    return _claim(
        session, response, claim_svc.add_evidence(session, principal, claim_id, body.file_ids)
    )


@router.post(
    "/claims/{claim_id}/review",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_ACTION,
    summary="Start reviewing a claim (proposed)",
)
def review_claim(
    claim_id: uuid.UUID,
    body: CloseIn,
    session: DbSession,
    response: Response,
    principal: ClaimDecide,
    if_match: IfMatchHeader = None,
) -> ClaimOut:
    return _claim(
        session, response, claim_svc.review(session, principal, claim_id, body.note, if_match)
    )


@router.post(
    "/claims/{claim_id}/decide",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_ACTION,
    summary="Approve or reject a claim; not by the person who raised it (proposed)",
)
def decide_claim(
    claim_id: uuid.UUID,
    body: ClaimDecision,
    session: DbSession,
    response: Response,
    principal: ClaimDecide,
    if_match: IfMatchHeader = None,
) -> ClaimOut:
    return _claim(session, response, claim_svc.decide(session, principal, claim_id, body, if_match))


@router.post(
    "/claims/{claim_id}/settle",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_ACTION,
    summary="Record how an approved claim was settled, e.g. the Tally credit note (proposed)",
)
def settle_claim(
    claim_id: uuid.UUID,
    body: ClaimSettle,
    session: DbSession,
    response: Response,
    principal: ClaimDecide,
    if_match: IfMatchHeader = None,
) -> ClaimOut:
    return _claim(session, response, claim_svc.settle(session, principal, claim_id, body, if_match))


@router.post(
    "/claims/{claim_id}/close",
    tags=["Logistics"],
    response_model_exclude_none=True,
    response_model=ClaimOut,
    responses=_ACTION,
    summary="Close a settled or rejected claim, or withdraw an open one (proposed)",
)
def close_claim(
    claim_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: ClaimDecide,
    if_match: IfMatchHeader = None,
) -> ClaimOut:
    return _claim(
        session, response, claim_svc.close(session, principal, claim_id, body.reason, if_match)
    )


# --- public (no sign-in; the token is the credential) -----------------------------------------
def _limiter(request: Request) -> RateLimiter:
    app = request.app
    if not hasattr(app.state, "public_limiter"):
        app.state.public_limiter = RateLimiter(app.state.settings.public_rate_limit, 600)
    return app.state.public_limiter  # type: ignore[no-any-return]


def _public_headers(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex"


@public_router.get(
    "/public/delivery-confirmations/{token}",
    tags=["Customer Confirmation"],
    response_model_exclude_none=True,
    response_model=PublicConfirmationView,
    responses={
        404: {"description": "Invalid, expired, revoked or already-used token."},
        429: {"description": "Too many requests."},
    },
    summary="Resolve a secure customer confirmation link",
)
def public_view(
    token: str, request: Request, response: Response, session: DbSession, settings: Settings
) -> PublicConfirmationView:
    _public_headers(response)
    _limiter(request).hit(client_key(request))
    return delivery.public_view(session, settings, token)


@public_router.post(
    "/public/delivery-confirmations/{token}/submit",
    tags=["Customer Confirmation"],
    status_code=201,
    response_model_exclude_none=True,
    response_model=DeliveryConfirmationOut,
    responses={
        **_CONFLICT,
        404: {"description": "Invalid or used token."},
        429: {"description": "Too many requests."},
    },
    summary="Submit customer receipt confirmation",
)
def public_submit(
    token: str,
    request: Request,
    body: PublicConfirmationSubmit,
    session: DbSession,
    settings: Settings,
) -> JSONResponse:
    _limiter(request).hit(client_key(request))
    c = delivery.submit_public(session, settings, token, body)
    session.commit()
    # Internal ids stay internal: the customer gets back what they submitted.
    out = DeliveryConfirmationOut(
        receipt_status=c.receipt_status,
        confirmer_name=c.confirmer_name,
        confirmed_at=c.confirmed_at or c.created_at,
        received_at=c.received_at,
        condition=c.condition,
        verification_method="secure_token",
    )
    return JSONResponse(
        _out(out),
        status_code=201,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
