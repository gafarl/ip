"""Staff-facing Tally services: connectors, companies, sync runs, errors and ledger mapping.

Every Tally permission is company-wide only (ADR 0009): imported finance data is not
split by territory or owner.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.common import employee_refs
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.tally import connector as proto
from gbo_api.modules.tally.importer import suggest
from gbo_api.modules.tally.models import (
    ConnectorJob,
    CreditNoteSnapshot,
    ExternalSystem,
    InvoiceSnapshot,
    LedgerMap,
    OutstandingSnapshot,
    PayloadBatch,
    ReceiptSnapshot,
    ReconciliationResult,
    SyncError,
    SyncRun,
    TallyCompany,
    TallyConnector,
)
from gbo_api.modules.tally.records import RECORD_TYPES
from gbo_api.modules.tally.schemas import (
    BatchSummary,
    CompanyCreate,
    CompanyOut,
    CompanyPatch,
    ConnectorCredential,
    ConnectorOut,
    LedgerMapOut,
    OrganisationRef,
    ReconciliationOut,
    SyncErrorOut,
    TallySyncRequest,
)
from gbo_api.modules.tally.schemas import SyncRun as SyncRunOut
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import ApiError, conflict, not_found
from gbo_api.shared.pagination import PageParams

READ = "tally.read"
SYNC = "tally.sync.request"
MAPPING = "tally.mapping.manage"
CONNECTORS = "tally.connectors.manage"
STALE_AFTER = timedelta(minutes=10)
_ORDER: dict[str, int] = {t: i for i, t in enumerate(RECORD_TYPES)}
CREDENTIAL_NOTICE = (
    "Copy this credential into the connector's configuration now. It is shown only once and "
    "cannot be recovered; rotate it if it is lost."
)


def _invalid(message: str, field: str) -> ApiError:
    return ApiError(
        422,
        "VALIDATION_ERROR",
        message,
        details={"field_errors": [{"field": field, "message": message}]},
    )


def _audit(
    session: Session,
    principal: Principal,
    entity: str,
    action: str,
    record_id: uuid.UUID,
    *,
    old: dict[str, Any] | None = None,
    new: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    audit.record(
        session,
        entity=entity,
        action=action,  # type: ignore[arg-type]
        record_id=record_id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=new,
        reason=reason,
    )


# --- connectors ----------------------------------------------------------------------------
def _health(c: TallyConnector) -> str:
    if c.status == "revoked":
        return "revoked"
    if c.last_heartbeat_at is None:
        return "never_seen"
    if c.last_heartbeat_at < proto.now() - STALE_AFTER:
        return "stale"
    return c.last_status or "online"


def connectors_out(session: Session, rows: Sequence[TallyConnector]) -> list[ConnectorOut]:
    people = employee_refs(session, [c.created_by for c in rows])
    moment = proto.now()
    return [
        ConnectorOut(
            id=c.id,
            connector_name=c.connector_name,
            status=c.status,  # type: ignore[arg-type]
            health=_health(c),  # type: ignore[arg-type]
            last_heartbeat_at=c.last_heartbeat_at,
            last_version=c.last_version,
            reported_companies=list(c.reported_companies or []),
            previous_credential_valid_until=(
                c.previous_valid_until
                if c.previous_valid_until and c.previous_valid_until > moment
                else None
            ),
            created_at=c.created_at,
            created_by=people.get(c.created_by),
            rotated_at=c.rotated_at,
            revoked_at=c.revoked_at,
            revoke_reason=c.revoke_reason,
            version=c.row_version,
        )
        for c in rows
    ]


def list_connectors(session: Session) -> list[TallyConnector]:
    return list(session.scalars(select(TallyConnector).order_by(TallyConnector.created_at)))


def get_connector(
    session: Session, connector_id: uuid.UUID, *, lock: bool = False
) -> TallyConnector:
    query = select(TallyConnector).where(TallyConnector.id == connector_id)
    c = session.scalars(query.with_for_update() if lock else query).first()
    if c is None:
        raise not_found("Connector not found.")
    return c


def create_connector(session: Session, principal: Principal, name: str) -> ConnectorCredential:
    if session.scalar(select(TallyConnector.id).where(TallyConnector.connector_name == name)):
        raise conflict("A connector with this name already exists.", "DUPLICATE_CONNECTOR")
    credential, digest = proto.new_credential()
    c = TallyConnector(
        connector_name=name, credential_hash=digest, created_by=principal.employee_id
    )
    session.add(c)
    session.flush()
    _audit(session, principal, "integration.tally_connectors", "insert", c.id, new={"name": name})
    return ConnectorCredential(
        connector=connectors_out(session, [c])[0], credential=credential, notice=CREDENTIAL_NOTICE
    )


def rotate_credential(
    session: Session, principal: Principal, connector_id: uuid.UUID, if_match: str | None
) -> ConnectorCredential:
    c = get_connector(session, connector_id, lock=True)
    check_if_match(if_match, c.row_version)
    if c.status != "active":
        raise conflict("A revoked connector cannot be given a new credential.", "CONNECTOR_REVOKED")
    credential, digest = proto.new_credential()
    moment = proto.now()
    # The old credential keeps working for a grace period so the connector can be updated.
    c.previous_credential_hash = c.credential_hash
    c.previous_valid_until = moment + proto.ROTATION_GRACE
    c.credential_hash = digest
    c.rotated_at = moment
    c.rotated_by = principal.employee_id
    session.flush()
    _audit(
        session,
        principal,
        "integration.tally_connectors",
        "update",
        c.id,
        new={"credential": "rotated", "previous_valid_until": c.previous_valid_until.isoformat()},
    )
    return ConnectorCredential(
        connector=connectors_out(session, [c])[0], credential=credential, notice=CREDENTIAL_NOTICE
    )


def revoke_connector(
    session: Session,
    principal: Principal,
    connector_id: uuid.UUID,
    reason: str,
    if_match: str | None,
) -> TallyConnector:
    c = get_connector(session, connector_id, lock=True)
    check_if_match(if_match, c.row_version)
    if c.status == "revoked":
        raise conflict("This connector is already revoked.", "CONNECTOR_REVOKED")
    c.status = "revoked"
    c.revoked_at = proto.now()
    c.revoked_by = principal.employee_id
    c.revoke_reason = reason
    c.previous_credential_hash = None
    c.previous_valid_until = None
    # Work queued for it can never be collected now.
    for job in session.scalars(
        select(ConnectorJob)
        .where(ConnectorJob.connector_id == c.id, ConnectorJob.status.in_(("queued", "leased")))
        .with_for_update()
    ):
        _cancel_job(session, job, "The connector was revoked.")
    session.flush()
    _audit(
        session,
        principal,
        "integration.tally_connectors",
        "status_change",
        c.id,
        old={"status": "active"},
        new={"status": "revoked"},
        reason=reason,
    )
    return c


# --- companies --------------------------------------------------------------------------------
def _scopes(scopes: Sequence[str] | None) -> list[str]:
    return list(dict.fromkeys(scopes)) if scopes else list(RECORD_TYPES)


def companies_out(session: Session, rows: Sequence[TallyCompany]) -> list[CompanyOut]:
    names: dict[uuid.UUID, str] = dict(
        session.execute(
            select(TallyConnector.id, TallyConnector.connector_name).where(
                TallyConnector.id.in_({r.connector_id for r in rows if r.connector_id})
            )
        )
        .tuples()
        .all()
    )
    last_ok: dict[uuid.UUID, Any] = dict(
        session.execute(
            select(SyncRun.tally_company_id, func.max(SyncRun.completed_at))
            .where(
                SyncRun.tally_company_id.in_([r.id for r in rows]),
                SyncRun.status.in_(("succeeded", "partial")),
                SyncRun.sync_type == "export_tally_data",
            )
            .group_by(SyncRun.tally_company_id)
        )
        .tuples()
        .all()
    )
    return [
        CompanyOut(
            id=r.id,
            tally_company_name=r.tally_company_name,
            tally_company_guid=r.tally_company_guid,
            connector_id=r.connector_id,
            connector_name=names.get(r.connector_id) if r.connector_id else None,
            financial_year_start=r.financial_year_start,
            financial_year_end=r.financial_year_end,
            is_primary=r.is_primary,
            is_active=r.is_active,
            allowed_scopes=list(r.allowed_scopes),
            last_successful_sync_at=last_ok.get(r.id),
            version=r.row_version,
        )
        for r in rows
    ]


def list_companies(session: Session) -> list[TallyCompany]:
    return list(
        session.scalars(
            select(TallyCompany).order_by(
                TallyCompany.is_primary.desc(), TallyCompany.tally_company_name
            )
        )
    )


def get_company(session: Session, company_id: uuid.UUID, *, lock: bool = False) -> TallyCompany:
    query = select(TallyCompany).where(TallyCompany.id == company_id)
    company = session.scalars(query.with_for_update() if lock else query).first()
    if company is None:
        raise not_found("Tally company not found.")
    return company


def _check_fy(start: object, end: object) -> None:
    if start is not None and end is not None and start >= end:  # type: ignore[operator]
        raise _invalid("The financial year must end after it starts.", "financial_year_end")


def _save_company(session: Session) -> None:
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        text = str(exc.orig)
        if "uq_tally_companies_primary" in text:
            raise conflict("Another company is already primary.", "PRIMARY_EXISTS") from None
        if "uq_tally_companies_guid" in text:
            raise conflict(
                "This Tally company GUID is already registered.", "DUPLICATE_COMPANY"
            ) from None
        if "uq_tally_companies_name" in text:
            raise conflict(
                "This connector already serves a company with this name.", "DUPLICATE_COMPANY"
            ) from None
        raise


def create_company(session: Session, principal: Principal, body: CompanyCreate) -> TallyCompany:
    connector = get_connector(session, body.connector_id)
    if connector.status != "active":
        raise conflict("This connector is revoked.", "CONNECTOR_REVOKED")
    _check_fy(body.financial_year_start, body.financial_year_end)
    system_id = session.scalar(
        select(ExternalSystem.id).where(ExternalSystem.system_code == "TALLYPRIME")
    )
    assert system_id is not None, "migration 0008 seeds the TALLYPRIME external system"
    company = TallyCompany(
        external_system_id=system_id,
        connector_id=connector.id,
        tally_company_name=body.tally_company_name,
        tally_company_guid=body.tally_company_guid,
        financial_year_start=body.financial_year_start,
        financial_year_end=body.financial_year_end,
        is_primary=body.is_primary,
        is_active=True,
        allowed_scopes=_scopes(body.allowed_scopes),
        created_by=principal.employee_id,
    )
    session.add(company)
    _save_company(session)
    _audit(
        session,
        principal,
        "integration.tally_companies",
        "insert",
        company.id,
        new={"name": company.tally_company_name, "connector_id": str(connector.id)},
    )
    return company


def update_company(
    session: Session,
    principal: Principal,
    company_id: uuid.UUID,
    body: CompanyPatch,
    if_match: str | None,
) -> TallyCompany:
    company = get_company(session, company_id, lock=True)
    check_if_match(if_match, company.row_version)
    changes = body.model_dump(exclude_unset=True)
    for key in ("is_primary", "is_active", "allowed_scopes"):
        if key in changes and changes[key] is None:
            raise _invalid("This field cannot be empty.", key)
    if (
        changes.get("connector_id")
        and get_connector(session, changes["connector_id"]).status != "active"
    ):
        raise conflict("This connector is revoked.", "CONNECTOR_REVOKED")
    if "allowed_scopes" in changes:
        changes["allowed_scopes"] = _scopes(changes["allowed_scopes"])
    _check_fy(
        changes.get("financial_year_start", company.financial_year_start),
        changes.get("financial_year_end", company.financial_year_end),
    )
    old = {k: str(getattr(company, k)) for k in changes}
    for key, value in changes.items():
        setattr(company, key, value)
    _save_company(session)
    _audit(
        session,
        principal,
        "integration.tally_companies",
        "update",
        company.id,
        old=old,
        new={k: str(v) for k, v in changes.items()},
    )
    return company


# --- sync runs --------------------------------------------------------------------------------
def runs_out(
    session: Session, rows: Sequence[SyncRun], *, detail: bool = False
) -> list[SyncRunOut]:
    ids = [r.id for r in rows]
    names: dict[uuid.UUID, str] = dict(
        session.execute(
            select(TallyCompany.id, TallyCompany.tally_company_name).where(
                TallyCompany.id.in_({r.tally_company_id for r in rows})
            )
        )
        .tuples()
        .all()
    )
    open_errors: dict[uuid.UUID, int] = dict(
        session.execute(
            select(SyncError.sync_run_id, func.count())
            .where(SyncError.sync_run_id.in_(ids), SyncError.resolved_at.is_(None))
            .group_by(SyncError.sync_run_id)
        )
        .tuples()
        .all()
    )
    jobs: dict[uuid.UUID, str] = dict(
        session.execute(
            select(ConnectorJob.sync_run_id, ConnectorJob.status).where(
                ConnectorJob.sync_run_id.in_(ids)
            )
        )
        .tuples()
        .all()
    )
    people = employee_refs(session, [r.requested_by for r in rows])
    out = []
    for r in rows:
        item = SyncRunOut(
            id=r.id,
            tally_company_id=r.tally_company_id,
            tally_company_name=names.get(r.tally_company_id, ""),
            sync_type=r.sync_type,  # type: ignore[arg-type]
            status=r.status,  # type: ignore[arg-type]
            data_scope=list(r.data_scope),
            mode=r.mode,  # type: ignore[arg-type]
            from_date=r.from_date,
            to_date=r.to_date,
            requested_at=r.requested_at,
            requested_by=people.get(r.requested_by) if r.requested_by else None,
            started_at=r.started_at,
            completed_at=r.completed_at,
            records_read=r.records_read,
            records_created=r.records_created,
            records_updated=r.records_updated,
            records_rejected=r.records_rejected,
            error_count=r.error_count,
            open_error_count=open_errors.get(r.id, 0),
            error_summary=r.error_summary,
            job_status=jobs.get(r.id),
        )
        if detail:
            item.reconciliation = sorted(
                [
                    ReconciliationOut(
                        record_type=x.record_type,
                        expected_count=x.expected_count,
                        actual_count=x.actual_count,
                        expected_amount=_money(x.expected_amount),
                        actual_amount=_money(x.actual_amount),
                        status=x.status,  # type: ignore[arg-type]
                    )
                    for x in session.scalars(
                        select(ReconciliationResult)
                        .where(ReconciliationResult.sync_run_id == r.id)
                        .order_by(ReconciliationResult.created_at, ReconciliationResult.record_type)
                    )
                ],
                key=lambda x: _ORDER.get(x.record_type, 9),
            )
            item.batches = [
                BatchSummary(
                    batch_no=b.batch_no,
                    record_type=(b.payload or {}).get("record_type"),
                    record_count=b.record_count,
                    received_at=b.received_at,
                    purged=b.purged_at is not None,
                )
                for b in session.scalars(
                    select(PayloadBatch)
                    .where(PayloadBatch.sync_run_id == r.id)
                    .order_by(PayloadBatch.batch_no)
                )
            ]
        out.append(item)
    return out


def _money(value: object) -> str | None:
    return None if value is None else f"{value:.2f}"


def list_runs(
    session: Session,
    page: PageParams,
    *,
    status: list[str] | None = None,
    company_id: uuid.UUID | None = None,
) -> tuple[list[SyncRun], int]:
    conditions: list[ColumnElement[bool]] = []
    if status:
        conditions.append(SyncRun.status.in_(status))
    if company_id:
        conditions.append(SyncRun.tally_company_id == company_id)
    total = session.scalar(select(func.count()).select_from(SyncRun).where(*conditions)) or 0
    rows = session.scalars(
        select(SyncRun)
        .where(*conditions)
        .order_by(SyncRun.requested_at.desc(), SyncRun.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def get_run(session: Session, run_id: uuid.UUID, *, lock: bool = False) -> SyncRun:
    run = session.get(SyncRun, run_id, with_for_update=lock)
    if run is None:
        raise not_found("Sync run not found.")
    return run


def request_sync(session: Session, principal: Principal, body: TallySyncRequest) -> SyncRun:
    company = get_company(session, body.tally_company_id, lock=True)
    if not company.is_active:
        raise conflict("This Tally company is not active.", "COMPANY_INACTIVE")
    if company.connector_id is None:
        raise conflict("No connector serves this Tally company yet.", "NO_CONNECTOR")
    connector = get_connector(session, company.connector_id)
    if connector.status != "active":
        raise conflict("The connector for this company is revoked.", "CONNECTOR_REVOKED")
    scope: list[str] = []
    if body.sync_type == "export_tally_data":
        unknown = [s for s in body.data_scope if s not in RECORD_TYPES]
        if unknown:
            # The spec's broad "vouchers" scope is not offered: each voucher kind is asked for
            # by name so nothing is read from Tally that is not needed.
            raise _invalid(f"Unsupported data scope: {', '.join(unknown)}.", "data_scope")
        scope = list(dict.fromkeys(body.data_scope or company.allowed_scopes))
        refused = [s for s in scope if s not in company.allowed_scopes]
        if refused:
            raise ApiError(
                403,
                "SCOPE_NOT_ALLOWED",
                "This company is not approved for: " + ", ".join(refused) + ".",
            )
    elif body.data_scope:
        raise _invalid("A connection test reads no data.", "data_scope")
    busy = session.scalar(
        select(SyncRun.id).where(
            SyncRun.tally_company_id == company.id, SyncRun.status.in_(("queued", "running"))
        )
    )
    if busy:
        raise conflict(
            "A sync for this company is already queued or running.",
            "SYNC_IN_PROGRESS",
            {"sync_run_id": str(busy)},
        )
    run = SyncRun(
        tally_company_id=company.id,
        sync_type=body.sync_type,
        status="queued",
        requested_by=principal.employee_id,
        data_scope=scope,
        mode=body.mode,
        from_date=body.from_date,
        to_date=body.to_date,
    )
    session.add(run)
    session.flush()
    session.add(
        ConnectorJob(
            connector_id=connector.id,
            sync_run_id=run.id,
            tally_company_id=company.id,
            job_type=body.sync_type,
            payload=proto.job_payload(run, company.tally_company_name, company.tally_company_guid),
        )
    )
    session.flush()
    session.refresh(run)
    _audit(
        session,
        principal,
        "integration.tally_sync_runs",
        "insert",
        run.id,
        new={"sync_type": run.sync_type, "data_scope": scope, "mode": run.mode},
    )
    return run


def _cancel_job(session: Session, job: ConnectorJob, message: str) -> None:
    job.status = "cancelled"
    job.lease_expires_at = None
    job.completed_at = proto.now()
    run = session.get(SyncRun, job.sync_run_id)
    if run is not None and run.status in ("queued", "running"):
        run.status = "cancelled"
        run.completed_at = proto.now()
        run.error_summary = message


def cancel_run(session: Session, principal: Principal, run_id: uuid.UUID, reason: str) -> SyncRun:
    run = get_run(session, run_id, lock=True)
    if run.status not in ("queued", "running"):
        raise conflict("Only a queued or running sync can be cancelled.", "INVALID_STATUS")
    job = session.scalars(
        select(ConnectorJob).where(ConnectorJob.sync_run_id == run.id).with_for_update()
    ).first()
    if job is not None and job.status in ("completed", "failed"):
        raise conflict(
            "The connector has finished; the data is being imported.", "IMPORT_IN_PROGRESS"
        )
    old = run.status
    if job is not None:
        _cancel_job(session, job, f"Cancelled: {reason}")
    else:
        run.status = "cancelled"
        run.completed_at = proto.now()
    session.flush()
    _audit(
        session,
        principal,
        "integration.tally_sync_runs",
        "status_change",
        run.id,
        old={"status": old},
        new={"status": "cancelled"},
        reason=reason,
    )
    return run


# --- sync errors --------------------------------------------------------------------------
def errors_out(session: Session, rows: Sequence[SyncError]) -> list[SyncErrorOut]:
    people = employee_refs(session, [e.resolved_by for e in rows])
    return [
        SyncErrorOut(
            id=e.id,
            sync_run_id=e.sync_run_id,
            record_type=e.record_type,
            external_record_key=e.external_record_key,
            error_code=e.error_code,
            error_message=e.error_message,
            severity=e.severity,  # type: ignore[arg-type]
            occurred_at=e.occurred_at,
            resolved_at=e.resolved_at,
            resolved_by=people.get(e.resolved_by) if e.resolved_by else None,
            resolution_note=e.resolution_note,
        )
        for e in rows
    ]


def list_errors(
    session: Session,
    page: PageParams,
    *,
    run_id: uuid.UUID | None = None,
    open_only: bool = False,
) -> tuple[list[SyncError], int]:
    conditions: list[ColumnElement[bool]] = []
    if run_id:
        conditions.append(SyncError.sync_run_id == run_id)
    if open_only:
        conditions.append(SyncError.resolved_at.is_(None))
    total = session.scalar(select(func.count()).select_from(SyncError).where(*conditions)) or 0
    rows = session.scalars(
        select(SyncError)
        .where(*conditions)
        .order_by(SyncError.occurred_at.desc(), SyncError.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def resolve_error(
    session: Session, principal: Principal, error_id: uuid.UUID, note: str
) -> SyncError:
    error = session.get(SyncError, error_id, with_for_update=True)
    if error is None:
        raise not_found("Sync error not found.")
    if error.resolved_at is not None:
        raise conflict("This error is already resolved.", "ALREADY_RESOLVED")
    error.resolved_at = proto.now()
    error.resolved_by = principal.employee_id
    error.resolution_note = note
    session.flush()
    _audit(
        session,
        principal,
        "integration.tally_sync_errors",
        "update",
        error.id,
        new={"resolved": True},
        reason=note,
    )
    return error


# --- ledger mapping -------------------------------------------------------------------------
def org_refs(session: Session, ids: Sequence[uuid.UUID | None]) -> dict[uuid.UUID, OrganisationRef]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return {
        o.id: OrganisationRef(id=o.id, name=o.display_name or o.legal_name, gstin=o.gstin)
        for o in session.scalars(select(Organisation).where(Organisation.id.in_(wanted)))
    }


def ledgers_out(session: Session, rows: Sequence[LedgerMap]) -> list[LedgerMapOut]:
    orgs = org_refs(
        session, [r.organisation_id for r in rows] + [r.suggested_organisation_id for r in rows]
    )
    people = employee_refs(session, [r.mapped_by for r in rows])
    return [
        LedgerMapOut(
            id=r.id,
            tally_company_id=r.tally_company_id,
            tally_guid=r.tally_guid,
            tally_ledger_name=r.tally_ledger_name,
            parent_group=r.parent_group,
            gstin=r.gstin,
            mapping_status=r.mapping_status,  # type: ignore[arg-type]
            organisation=orgs.get(r.organisation_id) if r.organisation_id else None,
            suggested_organisation=(
                orgs.get(r.suggested_organisation_id) if r.suggested_organisation_id else None
            ),
            suggestion_reason=r.suggestion_reason,
            mapped_by=people.get(r.mapped_by) if r.mapped_by else None,
            mapped_at=r.mapped_at,
            last_synced_at=r.last_synced_at,
            version=r.row_version,
        )
        for r in rows
    ]


def list_ledgers(
    session: Session,
    page: PageParams,
    *,
    company_id: uuid.UUID | None = None,
    status: list[str] | None = None,
    parent_group: str | None = None,
    q: str | None = None,
) -> tuple[list[LedgerMap], int]:
    conditions: list[ColumnElement[bool]] = []
    if company_id:
        conditions.append(LedgerMap.tally_company_id == company_id)
    if status:
        conditions.append(LedgerMap.mapping_status.in_(status))
    if parent_group:
        conditions.append(LedgerMap.parent_group == parent_group)
    if q:
        like = f"%{q.lower()}%"
        conditions.append(
            or_(func.lower(LedgerMap.tally_ledger_name).like(like), LedgerMap.gstin.ilike(like))
        )
    total = session.scalar(select(func.count()).select_from(LedgerMap).where(*conditions)) or 0
    rows = session.scalars(
        select(LedgerMap)
        .where(*conditions)
        .order_by(LedgerMap.tally_ledger_name, LedgerMap.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def _ledger(session: Session, ledger_id: uuid.UUID) -> LedgerMap:
    ledger = session.get(LedgerMap, ledger_id, with_for_update=True)
    if ledger is None:
        raise not_found("Ledger not found.")
    return ledger


def _relink(session: Session, ledger: LedgerMap, organisation_id: uuid.UUID | None) -> None:
    """Point the ledger's current snapshots at the newly mapped customer (or at none)."""
    for model in (InvoiceSnapshot, ReceiptSnapshot, CreditNoteSnapshot):
        session.execute(
            update(model)
            .where(
                model.tally_company_id == ledger.tally_company_id,
                model.superseded_at.is_(None),
                (
                    model.party_ledger_guid == ledger.tally_guid
                    if ledger.tally_guid
                    else model.party_ledger_name == ledger.tally_ledger_name
                ),
            )
            .values(organisation_id=organisation_id)
        )
    if ledger.tally_guid:
        session.execute(
            update(OutstandingSnapshot)
            .where(
                OutstandingSnapshot.tally_company_id == ledger.tally_company_id,
                OutstandingSnapshot.party_ledger_guid == ledger.tally_guid,
            )
            .values(organisation_id=organisation_id)
        )


def confirm_ledger(
    session: Session,
    principal: Principal,
    ledger_id: uuid.UUID,
    organisation_id: uuid.UUID,
    if_match: str | None,
) -> LedgerMap:
    ledger = _ledger(session, ledger_id)
    check_if_match(if_match, ledger.row_version)
    if session.get(Organisation, organisation_id) is None:
        raise _invalid("Customer not found.", "organisation_id")
    old = {"status": ledger.mapping_status, "organisation_id": str(ledger.organisation_id)}
    ledger.organisation_id = organisation_id
    ledger.mapping_status = "confirmed"
    ledger.mapped_by = principal.employee_id
    ledger.mapped_at = proto.now()
    session.flush()
    _relink(session, ledger, organisation_id)
    _audit(
        session,
        principal,
        "integration.tally_ledger_maps",
        "update",
        ledger.id,
        old=old,
        new={"status": "confirmed", "organisation_id": str(organisation_id)},
    )
    return ledger


def unmap_ledger(
    session: Session,
    principal: Principal,
    ledger_id: uuid.UUID,
    reason: str,
    ignore: bool,
    if_match: str | None,
) -> LedgerMap:
    ledger = _ledger(session, ledger_id)
    check_if_match(if_match, ledger.row_version)
    old = {"status": ledger.mapping_status, "organisation_id": str(ledger.organisation_id)}
    was_confirmed = ledger.mapping_status == "confirmed"
    ledger.organisation_id = None
    ledger.mapped_by = principal.employee_id
    ledger.mapped_at = proto.now()
    if ignore:
        ledger.mapping_status = "ignored"
        ledger.suggested_organisation_id = None
        ledger.suggestion_reason = None
    else:
        ledger.mapping_status = "unmapped"
        suggest(session, ledger)
    session.flush()
    if was_confirmed:
        _relink(session, ledger, None)
    _audit(
        session,
        principal,
        "integration.tally_ledger_maps",
        "update",
        ledger.id,
        old=old,
        new={"status": ledger.mapping_status},
        reason=reason,
    )
    return ledger
