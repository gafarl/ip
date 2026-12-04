"""One polling cycle: heartbeat, fetch a job, run it, report the result.

Only the job types in JOB_TYPES run. Anything else the server sends is refused and reported
as failed: the connector never executes commands, queries or XML from the server.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from gbo_tally_connector.client import ApiClient
from gbo_tally_connector.sources import RECORD_TYPES, Source, SourceUnavailable

logger = logging.getLogger("gbo.connector")
MAX_BATCH = 500


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _failed(code: str, message: str) -> dict[str, Any]:
    return {
        "status": "failed",
        "completed_at": _now(),
        "errors": [{"error_code": code, "message": message[:1000]}],
    }


def _amount(record_type: str, record: dict[str, Any]) -> Decimal | None:
    key = {"ledgers": None, "outstanding": "pending_amount"}.get(record_type, "amount")
    if key is None:
        return None
    try:
        return Decimal(str(record.get(key)))
    except (InvalidOperation, ValueError):
        return None


def test_connection(api: ApiClient, source: Source, job: dict[str, Any]) -> dict[str, Any]:
    reachable, companies, _ = source.check()
    if not reachable:
        return _failed("TALLY_UNREACHABLE", "TallyPrime did not answer on the local network.")
    return {"status": "succeeded", "completed_at": _now(), "records_read": len(companies)}


def export_tally_data(api: ApiClient, source: Source, job: dict[str, Any]) -> dict[str, Any]:
    payload = job.get("payload") or {}
    if payload.get("schema_version") != "gbo.tally.v1":
        return _failed("UNSUPPORTED_SCHEMA", "This connector only speaks gbo.tally.v1.")
    scope = [s for s in payload.get("data_scope", []) if s in RECORD_TYPES]
    size = max(1, min(int(payload.get("max_batch_records") or MAX_BATCH), MAX_BATCH))
    batch_no = 0
    read = 0
    totals: list[dict[str, Any]] = []
    for record_type in scope:
        count = 0
        amount: Decimal | None = None if record_type == "ledgers" else Decimal(0)
        chunk: list[dict[str, Any]] = []
        for record in source.export(record_type, payload):
            count += 1
            value = _amount(record_type, record)
            if amount is not None and value is not None:
                amount += value
            chunk.append(record)
            if len(chunk) == size:
                batch_no += 1
                api.upload_batch(job["id"], batch_no, record_type, chunk)
                chunk = []
        if chunk:
            batch_no += 1
            api.upload_batch(job["id"], batch_no, record_type, chunk)
        read += count
        total: dict[str, Any] = {"record_type": record_type, "count": count}
        if amount is not None:
            total["amount"] = f"{amount:.2f}"
        totals.append(total)
    return {
        "status": "succeeded",
        "completed_at": _now(),
        "records_read": read,
        "records_imported": read,
        "control_totals": totals,
    }


JOB_TYPES: dict[str, Callable[[ApiClient, Source, dict[str, Any]], dict[str, Any]]] = {
    "test_connection": test_connection,
    "export_tally_data": export_tally_data,
}


def run_once(api: ApiClient, source: Source) -> str:
    """One cycle. Returns what happened: 'idle', or the job type and its result status."""
    reachable, companies, diagnostics = source.check()
    api.heartbeat("online" if reachable else "degraded", companies, diagnostics)
    job = api.next_job()
    if job is None:
        return "idle"
    handler = JOB_TYPES.get(str(job.get("job_type")))
    if handler is None:
        result = _failed("UNSUPPORTED_JOB", "This connector does not run that job type.")
    else:
        try:
            result = handler(api, source, job)
        except SourceUnavailable as exc:
            result = _failed("SOURCE_UNAVAILABLE", str(exc))
        except httpx.HTTPStatusError as exc:
            result = _failed(
                "UPLOAD_REJECTED", f"The server refused an upload ({exc.response.status_code})."
            )
        except Exception:  # report, do not leak details (they may contain Tally data)
            logger.exception("Job failed")
            result = _failed("CONNECTOR_ERROR", "The connector hit an unexpected error.")
    api.submit_result(job["id"], result)
    return f"{job.get('job_type')}:{result['status']}"
