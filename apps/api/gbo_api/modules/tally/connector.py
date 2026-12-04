"""The connector protocol: machine credential, heartbeat, job lease, batch upload, result.

The connector runs inside GBO's network next to TallyPrime and only ever makes outbound
calls to this API. It authenticates with its own bearer credential, never an employee's.
The server hands it only the job types below, with payloads the server itself writes:
it never sends commands, queries or Tally XML for the connector to run.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from gbo_api.modules.audit import service as audit
from gbo_api.modules.tally.models import (
    ConnectorJob,
    PayloadBatch,
    SyncError,
    SyncRun,
    TallyConnector,
)
from gbo_api.modules.tally.records import SCHEMA_VERSION
from gbo_api.modules.tally.schemas import (
    BatchReceipt,
    BatchUpload,
    ConnectorHeartbeat,
    ConnectorJobResult,
)
from gbo_api.shared import outbox
from gbo_api.shared.database import DbSession
from gbo_api.shared.errors import ApiError, conflict, forbidden, not_found, unauthenticated

CREDENTIAL_PREFIX = "gtc_"
LEASE = timedelta(minutes=15)
MAX_ATTEMPTS = 3
POLL_SECONDS = 60
PURGE_AFTER = timedelta(days=30)
ROTATION_GRACE = timedelta(hours=24)
MAX_DIAGNOSTICS_BYTES = 8_192
IMPORT_TOPIC = "tally.import"


def now() -> datetime:
    return datetime.now(UTC)


# --- credentials -----------------------------------------------------------------------------
def new_credential() -> tuple[str, str]:
    """A fresh credential and its hash. Only the hash is stored; the credential is shown once."""
    credential = CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
    return credential, hash_credential(credential)


def hash_credential(credential: str) -> str:
    return hashlib.sha256(credential.encode()).hexdigest()


def _deny(request: Request, reason: str) -> None:
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    with factory.begin() as session:
        audit.record(
            session,
            entity="integration.tally_connectors",
            action="deny",
            record_id=None,
            actor_employee_id=None,
            actor_type="integration",
            new={"method": request.method, "path": request.url.path},
            reason=reason,
        )


def get_connector(
    request: Request,
    session: DbSession,
    authorization: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> TallyConnector:
    scheme, _, credential = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not credential.startswith(CREDENTIAL_PREFIX):
        _deny(request, "missing or malformed connector credential")
        raise unauthenticated("A connector credential is required.")
    digest = hash_credential(credential.strip())
    connector = session.scalars(
        select(TallyConnector).where(
            TallyConnector.status == "active",
            or_(
                TallyConnector.credential_hash == digest,
                (TallyConnector.previous_credential_hash == digest)
                & (TallyConnector.previous_valid_until > now()),
            ),
        )
    ).first()
    if connector is None:
        _deny(request, "unknown, rotated or revoked connector credential")
        raise unauthenticated("The connector credential is not valid.")
    return connector


CurrentConnector = Annotated[TallyConnector, Depends(get_connector)]


def _audit(
    session: Session,
    connector: TallyConnector,
    entity: str,
    action: str,
    record_id: uuid.UUID,
    new: dict[str, Any],
) -> None:
    audit.record(
        session,
        entity=entity,
        action=action,  # type: ignore[arg-type]
        record_id=record_id,
        actor_employee_id=None,
        actor_type="integration",
        new={**new, "connector_id": str(connector.id)},
    )


# --- heartbeat --------------------------------------------------------------------------------
def heartbeat(session: Session, connector: TallyConnector, body: ConnectorHeartbeat) -> None:
    if body.connector_id != str(connector.id):
        raise forbidden("This credential belongs to another connector.", "CONNECTOR_MISMATCH")
    diagnostics = body.diagnostics
    if diagnostics is not None and len(json.dumps(diagnostics)) > MAX_DIAGNOSTICS_BYTES:
        diagnostics = {"truncated": True}
    connector.last_heartbeat_at = now()
    connector.last_status = body.status
    connector.last_version = body.version
    connector.reported_companies = list(body.tally_company_names)
    connector.diagnostics = diagnostics
    session.flush()


# --- job lease --------------------------------------------------------------------------------
def _fail_run(session: Session, run: SyncRun, message: str) -> None:
    run.status = "failed"
    run.completed_at = now()
    run.error_summary = message
    session.add(SyncError(sync_run_id=run.id, error_code="RUN_FAILED", error_message=message))
    run.error_count += 1


def _expire_leases(session: Session, connector: TallyConnector) -> None:
    stale = session.scalars(
        select(ConnectorJob)
        .where(
            ConnectorJob.connector_id == connector.id,
            ConnectorJob.status == "leased",
            ConnectorJob.lease_expires_at < now(),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        if job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
            job.completed_at = now()
            run = session.get(SyncRun, job.sync_run_id)
            if run is not None and run.status in ("queued", "running"):
                _fail_run(
                    session, run, f"The connector did not finish the job in {job.attempts} tries."
                )
        else:
            job.status = "queued"
        job.lease_expires_at = None


def lease_next(session: Session, connector: TallyConnector) -> ConnectorJob | None:
    _expire_leases(session, connector)
    job = session.scalars(
        select(ConnectorJob)
        .where(ConnectorJob.connector_id == connector.id, ConnectorJob.status == "queued")
        .order_by(ConnectorJob.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if job is None:
        session.flush()
        return None
    moment = now()
    job.status = "leased"
    job.attempts += 1
    job.leased_at = moment
    job.lease_expires_at = moment + LEASE
    run = session.get(SyncRun, job.sync_run_id, with_for_update=True)
    assert run is not None
    if run.status == "queued":
        run.status = "running"
        run.started_at = moment
    session.flush()
    _audit(
        session,
        connector,
        "integration.tally_connector_jobs",
        "status_change",
        job.id,
        {"status": "leased", "attempt": job.attempts},
    )
    return job


def _own_job(session: Session, connector: TallyConnector, job_id: uuid.UUID) -> ConnectorJob:
    job = session.scalars(
        select(ConnectorJob)
        .where(ConnectorJob.id == job_id, ConnectorJob.connector_id == connector.id)
        .with_for_update()
    ).first()
    if job is None:
        raise not_found("Job not found.")
    return job


def _require_leased(job: ConnectorJob) -> None:
    if job.status != "leased":
        raise conflict(
            "This job is not leased to the connector any more (finished, cancelled or expired).",
            "JOB_NOT_LEASED",
            {"status": job.status},
        )


# --- batches ----------------------------------------------------------------------------------
def batch_hash(record_type: str, records: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        {"record_type": record_type, "records": records},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def upload_batch(
    session: Session, connector: TallyConnector, job_id: uuid.UUID, body: BatchUpload
) -> tuple[BatchReceipt, bool]:
    """Store one uploaded batch. Returns (receipt, created). Resending the same batch is a no-op."""
    job = _own_job(session, connector, job_id)
    digest = batch_hash(body.record_type, body.records)
    existing = session.scalars(
        select(PayloadBatch).where(
            PayloadBatch.job_id == job.id, PayloadBatch.batch_no == body.batch_no
        )
    ).first()
    if existing is not None:
        if existing.sha256 != digest:
            raise conflict(
                "A different batch was already uploaded with this number.",
                "BATCH_CONFLICT",
                {"batch_no": body.batch_no},
            )
        return _receipt(existing, body.record_type, duplicate=True), False
    _require_leased(job)
    if job.job_type != "export_tally_data":
        raise conflict("This job does not take data.", "JOB_TAKES_NO_DATA")
    run = session.get(SyncRun, job.sync_run_id)
    assert run is not None
    if body.record_type not in run.data_scope:
        raise ApiError(
            422,
            "SCOPE_NOT_REQUESTED",
            "This record type was not requested for this sync run.",
            details={"record_type": body.record_type, "data_scope": run.data_scope},
        )
    moment = now()
    batch = PayloadBatch(
        job_id=job.id,
        sync_run_id=run.id,
        batch_no=body.batch_no,
        schema_version=body.schema_version,
        sha256=digest,
        record_count=len(body.records),
        payload={"record_type": body.record_type, "records": body.records},
        purge_after=moment + PURGE_AFTER,
    )
    session.add(batch)
    job.lease_expires_at = moment + LEASE  # uploading keeps the lease alive
    session.flush()
    return _receipt(batch, body.record_type, duplicate=False), True


def _receipt(batch: PayloadBatch, record_type: str, *, duplicate: bool) -> BatchReceipt:
    return BatchReceipt(
        batch_no=batch.batch_no,
        record_type=record_type,
        record_count=batch.record_count,
        sha256=batch.sha256,
        received_at=batch.received_at,
        duplicate=duplicate,
    )


# --- result ---------------------------------------------------------------------------------
def submit_result(
    session: Session, connector: TallyConnector, job_id: uuid.UUID, body: ConnectorJobResult
) -> None:
    job = _own_job(session, connector, job_id)
    if job.status in ("completed", "failed") and job.completed_at is not None:
        return  # a repeated result (e.g. a retry after a lost response) changes nothing
    _require_leased(job)
    run = session.get(SyncRun, job.sync_run_id, with_for_update=True)
    assert run is not None
    moment = now()
    job.status = "failed" if body.status == "failed" else "completed"
    job.completed_at = moment
    job.lease_expires_at = None
    for err in body.errors:
        session.add(
            SyncError(
                sync_run_id=run.id,
                record_type=err.record_type,
                external_record_key=err.external_record_key,
                error_code=err.error_code,
                error_message=err.message,
            )
        )
    run.error_count += len(body.errors)
    run.records_rejected += body.records_rejected
    if body.status == "failed":
        _fail_run(
            session,
            run,
            body.errors[0].message if body.errors else "The connector reported a failure.",
        )
    elif job.job_type == "test_connection":
        run.status = body.status if body.status == "succeeded" else "partial"
        run.completed_at = moment
        run.records_read = body.records_read
    else:
        outbox.enqueue(
            session,
            topic=IMPORT_TOPIC,
            payload={
                "sync_run_id": str(run.id),
                "connector_status": body.status,
                "control_totals": [t.model_dump(mode="json") for t in body.control_totals],
            },
            aggregate_type="tally_sync_run",
            aggregate_id=run.id,
            dedupe_key=f"{IMPORT_TOPIC}:{run.id}",
            max_attempts=5,
        )
    session.flush()
    _audit(
        session,
        connector,
        "integration.tally_connector_jobs",
        "status_change",
        job.id,
        {
            "status": job.status,
            "result": body.status,
            "records_read": body.records_read,
            "result_reference": body.result_reference,
        },
    )


def job_payload(run: SyncRun, company_name: str, company_guid: str | None) -> dict[str, Any]:
    """The only payload shape a connector receives: what to read, never how to read it."""
    return {
        "schema_version": SCHEMA_VERSION,
        "tally_company_name": company_name,
        "tally_company_guid": company_guid,
        "data_scope": list(run.data_scope),
        "from_date": run.from_date.isoformat() if run.from_date else None,
        "to_date": run.to_date.isoformat() if run.to_date else None,
        "mode": run.mode,
        "max_batch_records": 500,
    }
