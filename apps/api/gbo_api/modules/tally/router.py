"""TallyPrime integration endpoints (phase 5, ADR 0009).

Spec-defined paths follow OpenAPI v1.0; additions are proposals documented in
docs/api/openapi-changes.md. Connector endpoints take the connector's own bearer
credential and never an employee session.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse

from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.sales.router import _ACTION, _CONFLICT, _idem, _out
from gbo_api.modules.sales.schemas import ReasonIn
from gbo_api.modules.tally import connector as proto
from gbo_api.modules.tally import reports
from gbo_api.modules.tally import service as svc
from gbo_api.modules.tally.schemas import (
    Accepted,
    BatchReceipt,
    BatchUpload,
    CompanyCreate,
    CompanyList,
    CompanyOut,
    CompanyPatch,
    ConnectorCreate,
    ConnectorCredential,
    ConnectorHeartbeat,
    ConnectorJob,
    ConnectorJobEnvelope,
    ConnectorJobResult,
    ConnectorList,
    ConnectorOut,
    ConnectorStatus,
    CreditNotePage,
    DispatchInvoicePage,
    DispatchMatch,
    InvoicePage,
    LedgerConfirm,
    LedgerMapOut,
    LedgerMapPage,
    LedgerUnmap,
    MappingStatus,
    OutstandingPage,
    ReceiptPage,
    ResolveIn,
    SyncErrorOut,
    SyncErrorPage,
    SyncRunPage,
    SyncStatus,
    TallySyncRequest,
)
from gbo_api.modules.tally.schemas import SyncRun as SyncRunOut
from gbo_api.shared.concurrency import IfMatchHeader, etag
from gbo_api.shared.database import DbSession
from gbo_api.shared.idempotency import OptionalIdempotencyKeyHeader
from gbo_api.shared.pagination import Pagination

router = APIRouter()
TAGS: list[str | Any] = ["TallyPrime"]

Read = Annotated[Principal, Depends(require_permission(svc.READ, company_wide=True))]
Sync = Annotated[Principal, Depends(require_permission(svc.SYNC, company_wide=True))]
Mapping = Annotated[Principal, Depends(require_permission(svc.MAPPING, company_wide=True))]
Connectors = Annotated[Principal, Depends(require_permission(svc.CONNECTORS, company_wide=True))]
_UNAUTH: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing, rotated-out or revoked connector credential."}
}


# --- connector protocol -----------------------------------------------------------------------
@router.post(
    "/tally/connector/heartbeat",
    tags=TAGS,
    response_model=ConnectorStatus,
    responses=_UNAUTH,
    summary="Local connector heartbeat",
)
def heartbeat(
    body: ConnectorHeartbeat, session: DbSession, connector: proto.CurrentConnector
) -> ConnectorStatus:
    proto.heartbeat(session, connector, body)
    session.commit()
    return ConnectorStatus(
        accepted=True, server_time=proto.now(), next_poll_after_seconds=proto.POLL_SECONDS
    )


@router.get(
    "/tally/connector/jobs/next",
    tags=TAGS,
    response_model=ConnectorJobEnvelope,
    responses=_UNAUTH,
    summary="Fetch next queued Tally connector job",
)
def next_job(session: DbSession, connector: proto.CurrentConnector) -> ConnectorJobEnvelope:
    job = proto.lease_next(session, connector)
    session.commit()
    if job is None:
        return ConnectorJobEnvelope(job=None)
    return ConnectorJobEnvelope(
        job=ConnectorJob(id=job.id, job_type=job.job_type, payload=job.payload)  # type: ignore[arg-type]
    )


@router.post(
    "/tally/connector/jobs/{job_id}/batches",
    tags=TAGS,
    status_code=201,
    response_model=BatchReceipt,
    responses={
        **_UNAUTH,
        200: {"description": "The same batch was already received; nothing changed."},
        409: {"description": "Job not leased, or a different batch with this number exists."},
    },
    summary="Upload one batch of normalised Tally records (proposed)",
)
def upload_batch(
    job_id: uuid.UUID, body: BatchUpload, session: DbSession, connector: proto.CurrentConnector
) -> JSONResponse:
    receipt, created = proto.upload_batch(session, connector, job_id, body)
    session.commit()
    return JSONResponse(receipt.model_dump(mode="json"), status_code=201 if created else 200)


@router.post(
    "/tally/connector/jobs/{job_id}/result",
    tags=TAGS,
    status_code=202,
    response_model=Accepted,
    responses={**_UNAUTH, 409: {"description": "The job is not leased to this connector."}},
    summary="Submit connector job result",
)
def job_result(
    job_id: uuid.UUID,
    body: ConnectorJobResult,
    session: DbSession,
    connector: proto.CurrentConnector,
) -> Accepted:
    proto.submit_result(session, connector, job_id, body)
    session.commit()
    return Accepted()


# --- connectors -------------------------------------------------------------------------------
@router.get(
    "/tally/connectors",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=ConnectorList,
    summary="List Tally connectors and their health (proposed)",
)
def list_connectors(session: DbSession, principal: Read) -> ConnectorList:
    return ConnectorList(items=svc.connectors_out(session, svc.list_connectors(session)))


@router.post(
    "/tally/connectors",
    tags=TAGS,
    status_code=201,
    response_model_exclude_none=True,
    response_model=ConnectorCredential,
    responses=_CONFLICT,
    summary="Register a connector; its credential is shown once (proposed)",
)
def create_connector(
    body: ConnectorCreate, session: DbSession, response: Response, principal: Connectors
) -> ConnectorCredential:
    # Deliberately not idempotent-replayable: a stored response would keep the credential.
    out = svc.create_connector(session, principal, body.connector_name)
    session.commit()
    _no_store(response)
    response.headers["ETag"] = etag(out.connector.version)
    return out


@router.post(
    "/tally/connectors/{connector_id}/rotate-credential",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=ConnectorCredential,
    responses=_ACTION,
    summary="Issue a new connector credential; the old one works for 24 hours (proposed)",
)
def rotate_credential(
    connector_id: uuid.UUID,
    session: DbSession,
    response: Response,
    principal: Connectors,
    if_match: IfMatchHeader = None,
) -> ConnectorCredential:
    out = svc.rotate_credential(session, principal, connector_id, if_match)
    session.commit()
    _no_store(response)
    response.headers["ETag"] = etag(out.connector.version)
    return out


@router.post(
    "/tally/connectors/{connector_id}/revoke",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=ConnectorOut,
    responses=_ACTION,
    summary="Revoke a connector and cancel its queued work (proposed)",
)
def revoke_connector(
    connector_id: uuid.UUID,
    body: ReasonIn,
    session: DbSession,
    response: Response,
    principal: Connectors,
    if_match: IfMatchHeader = None,
) -> ConnectorOut:
    c = svc.revoke_connector(session, principal, connector_id, body.reason, if_match)
    session.commit()
    response.headers["ETag"] = etag(c.row_version)
    return svc.connectors_out(session, [c])[0]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


# --- companies --------------------------------------------------------------------------------
@router.get(
    "/tally/companies",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=CompanyList,
    summary="List Tally companies (proposed)",
)
def list_companies(session: DbSession, principal: Read) -> CompanyList:
    return CompanyList(items=svc.companies_out(session, svc.list_companies(session)))


@router.post(
    "/tally/companies",
    tags=TAGS,
    status_code=201,
    response_model_exclude_none=True,
    response_model=CompanyOut,
    responses=_CONFLICT,
    summary="Register a Tally company served by a connector (proposed)",
)
def create_company(
    request: Request,
    body: CompanyCreate,
    session: DbSession,
    principal: Connectors,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        c = svc.create_company(session, principal, body)
        return 201, _out(svc.companies_out(session, [c])[0]), {"ETag": etag(c.row_version)}

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.patch(
    "/tally/companies/{company_id}",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=CompanyOut,
    responses=_ACTION,
    summary="Update a Tally company (proposed)",
)
def update_company(
    company_id: uuid.UUID,
    body: CompanyPatch,
    session: DbSession,
    response: Response,
    principal: Connectors,
    if_match: IfMatchHeader = None,
) -> CompanyOut:
    c = svc.update_company(session, principal, company_id, body, if_match)
    session.commit()
    response.headers["ETag"] = etag(c.row_version)
    return svc.companies_out(session, [c])[0]


# --- sync runs --------------------------------------------------------------------------------
@router.get(
    "/tally/sync-runs",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=SyncRunPage,
    summary="List TallyPrime synchronisation runs",
)
def list_sync_runs(
    session: DbSession,
    page: Pagination,
    principal: Read,
    status: Annotated[list[SyncStatus] | None, Query()] = None,
    tally_company_id: uuid.UUID | None = None,
) -> SyncRunPage:
    rows, total = svc.list_runs(
        session, page, status=list(status) if status else None, company_id=tally_company_id
    )
    return SyncRunPage(items=svc.runs_out(session, rows), meta=page.meta(total))


@router.post(
    "/tally/sync-runs",
    tags=TAGS,
    status_code=202,
    response_model_exclude_none=True,
    response_model=SyncRunOut,
    responses={**_CONFLICT, 403: {"description": "Scope not approved for this company."}},
    summary="Request a TallyPrime synchronisation",
)
def request_sync(
    request: Request,
    body: TallySyncRequest,
    session: DbSession,
    principal: Sync,
    idempotency_key: OptionalIdempotencyKeyHeader = None,
) -> JSONResponse:
    def operation() -> tuple[int, Any, dict[str, str]]:
        run = svc.request_sync(session, principal, body)
        return (
            202,
            _out(svc.runs_out(session, [run])[0]),
            {"Location": f"/api/v1/tally/sync-runs/{run.id}"},
        )

    return _idem(request, session, principal, idempotency_key, body, operation, required=False)


@router.get(
    "/tally/sync-runs/{run_id}",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=SyncRunOut,
    summary="Get a sync run with its reconciliation and batches (proposed)",
)
def get_sync_run(run_id: uuid.UUID, session: DbSession, principal: Read) -> SyncRunOut:
    return svc.runs_out(session, [svc.get_run(session, run_id)], detail=True)[0]


@router.post(
    "/tally/sync-runs/{run_id}/cancel",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=SyncRunOut,
    responses=_CONFLICT,
    summary="Cancel a queued or running sync (proposed)",
)
def cancel_sync_run(
    run_id: uuid.UUID, body: ReasonIn, session: DbSession, principal: Sync
) -> SyncRunOut:
    run = svc.cancel_run(session, principal, run_id, body.reason)
    session.commit()
    return svc.runs_out(session, [run], detail=True)[0]


# --- sync errors --------------------------------------------------------------------------
@router.get(
    "/tally/sync-errors",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=SyncErrorPage,
    summary="List Tally sync errors (proposed)",
)
def list_sync_errors(
    session: DbSession,
    page: Pagination,
    principal: Read,
    sync_run_id: uuid.UUID | None = None,
    open_only: bool = False,
) -> SyncErrorPage:
    rows, total = svc.list_errors(session, page, run_id=sync_run_id, open_only=open_only)
    return SyncErrorPage(items=svc.errors_out(session, rows), meta=page.meta(total))


@router.post(
    "/tally/sync-errors/{error_id}/resolve",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=SyncErrorOut,
    responses=_CONFLICT,
    summary="Mark a sync error as dealt with (proposed)",
)
def resolve_sync_error(
    error_id: uuid.UUID, body: ResolveIn, session: DbSession, principal: Mapping
) -> SyncErrorOut:
    e = svc.resolve_error(session, principal, error_id, body.note)
    session.commit()
    return svc.errors_out(session, [e])[0]


# --- ledger mapping -------------------------------------------------------------------------
@router.get(
    "/tally/ledger-maps",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=LedgerMapPage,
    summary="List Tally ledgers and their customer mapping (proposed)",
)
def list_ledger_maps(
    session: DbSession,
    page: Pagination,
    principal: Read,
    tally_company_id: uuid.UUID | None = None,
    status: Annotated[list[MappingStatus] | None, Query()] = None,
    parent_group: Annotated[str | None, Query(max_length=300)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> LedgerMapPage:
    rows, total = svc.list_ledgers(
        session,
        page,
        company_id=tally_company_id,
        status=list(status) if status else None,
        parent_group=parent_group,
        q=q,
    )
    return LedgerMapPage(items=svc.ledgers_out(session, rows), meta=page.meta(total))


def _ledger(session: DbSession, response: Response, ledger: Any) -> LedgerMapOut:
    session.commit()
    response.headers["ETag"] = etag(ledger.row_version)
    return svc.ledgers_out(session, [ledger])[0]


@router.post(
    "/tally/ledger-maps/{ledger_id}/confirm",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=LedgerMapOut,
    responses=_ACTION,
    summary="Confirm which customer a Tally ledger belongs to (proposed)",
)
def confirm_ledger(
    ledger_id: uuid.UUID,
    body: LedgerConfirm,
    session: DbSession,
    response: Response,
    principal: Mapping,
    if_match: IfMatchHeader = None,
) -> LedgerMapOut:
    ledger = svc.confirm_ledger(session, principal, ledger_id, body.organisation_id, if_match)
    return _ledger(session, response, ledger)


@router.post(
    "/tally/ledger-maps/{ledger_id}/unmap",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=LedgerMapOut,
    responses=_ACTION,
    summary="Remove a ledger's mapping, or mark it as not a customer (proposed)",
)
def unmap_ledger(
    ledger_id: uuid.UUID,
    body: LedgerUnmap,
    session: DbSession,
    response: Response,
    principal: Mapping,
    if_match: IfMatchHeader = None,
) -> LedgerMapOut:
    ledger = svc.unmap_ledger(session, principal, ledger_id, body.reason, body.ignore, if_match)
    return _ledger(session, response, ledger)


# --- imported data -------------------------------------------------------------------------
Q = Annotated[str | None, Query(max_length=200)]


@router.get(
    "/tally/invoices",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=InvoicePage,
    summary="Sales invoices imported from Tally, current version only (proposed)",
)
def list_invoices(
    session: DbSession,
    page: Pagination,
    principal: Read,
    tally_company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: Q = None,
    include_cancelled: bool = False,
) -> InvoicePage:
    rows, total = reports.list_invoices(
        session,
        page,
        company_id=tally_company_id,
        organisation_id=organisation_id,
        q=q,
        include_cancelled=include_cancelled,
    )
    return InvoicePage(items=reports.invoices_out(session, rows), meta=page.meta(total))


@router.get(
    "/tally/receipts",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=ReceiptPage,
    summary="Receipts imported from Tally, with bill allocations (proposed)",
)
def list_receipts(
    session: DbSession,
    page: Pagination,
    principal: Read,
    tally_company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: Q = None,
    include_cancelled: bool = False,
) -> ReceiptPage:
    rows, total = reports.list_receipts(
        session,
        page,
        company_id=tally_company_id,
        organisation_id=organisation_id,
        q=q,
        include_cancelled=include_cancelled,
    )
    return ReceiptPage(items=reports.receipts_out(session, rows), meta=page.meta(total))


@router.get(
    "/tally/credit-notes",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=CreditNotePage,
    summary="Credit notes imported from Tally (proposed)",
)
def list_credit_notes(
    session: DbSession,
    page: Pagination,
    principal: Read,
    tally_company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    q: Q = None,
    include_cancelled: bool = False,
) -> CreditNotePage:
    rows, total = reports.list_credit_notes(
        session,
        page,
        company_id=tally_company_id,
        organisation_id=organisation_id,
        q=q,
        include_cancelled=include_cancelled,
    )
    return CreditNotePage(items=reports.credit_notes_out(session, rows), meta=page.meta(total))


@router.get(
    "/tally/outstanding",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=OutstandingPage,
    summary="Outstanding bills as of the latest sync (provisional, proposed)",
)
def list_outstanding(
    session: DbSession,
    page: Pagination,
    principal: Read,
    tally_company_id: uuid.UUID | None = None,
    organisation_id: uuid.UUID | None = None,
    overdue_only: bool = False,
) -> OutstandingPage:
    run, items, total, pending = reports.outstanding(
        session,
        page,
        company_id=tally_company_id,
        organisation_id=organisation_id,
        overdue_only=overdue_only,
    )
    return OutstandingPage(
        as_of_date=None if run is None else reports.as_of_date(session, run.id),
        sync_run_id=None if run is None else run.id,
        total_pending=reports.money(pending),
        items=items,
        meta=page.meta(total),
    )


@router.get(
    "/tally/reconciliation/dispatch-invoices",
    tags=TAGS,
    response_model_exclude_none=True,
    response_model=DispatchInvoicePage,
    summary="Match dispatched consignments to Tally invoices (provisional, proposed)",
)
def dispatch_invoices(
    session: DbSession,
    page: Pagination,
    principal: Read,
    match: DispatchMatch | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> DispatchInvoicePage:
    items, total, counts = reports.dispatch_invoices(
        session, page, match=match, from_date=from_date, to_date=to_date
    )
    return DispatchInvoicePage(counts=counts, items=items, meta=page.meta(total))
