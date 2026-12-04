"""Command centre dashboards and CSV reports (phase 7, ADR 0012). All read-only."""

from __future__ import annotations

import uuid
from datetime import date
from enum import Enum
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from gbo_api.modules.identity.dependencies import require_permission
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.reports import service as svc
from gbo_api.modules.reports.schemas import Dashboard, ReportInfo
from gbo_api.shared.database import DbSession

router = APIRouter()
TAG: list[str | Enum] = ["Intelligence"]

View = Annotated[Principal, Depends(require_permission(svc.VIEW))]
Reports = Annotated[Principal, Depends(require_permission(svc.REPORTS))]
FromDate = Annotated[date | None, Query()]
ToDate = Annotated[date | None, Query()]
Facility = Annotated[uuid.UUID | None, Query()]


@router.get(
    "/intelligence/dashboard",
    tags=TAG,
    response_model=Dashboard,
    summary="Command-centre KPI snapshot (draft definitions)",
)
def get_dashboard(
    session: DbSession,
    principal: View,
    from_date: FromDate = None,
    to_date: ToDate = None,
    facility_id: Facility = None,
) -> Dashboard:
    return svc.dashboard(session, principal, svc.make_filters(from_date, to_date, facility_id))


@router.get(
    "/reports",
    tags=TAG,
    response_model=list[ReportInfo],
    summary="CSV reports the signed-in person may export",
)
def list_reports(principal: Reports) -> list[ReportInfo]:
    return svc.available_reports(principal)


@router.get(
    "/reports/{report}/export.csv",
    tags=TAG,
    summary="Export a report as CSV (audited)",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_report(
    report: str,
    session: DbSession,
    principal: Reports,
    from_date: FromDate = None,
    to_date: ToDate = None,
    facility_id: Facility = None,
) -> Response:
    result = svc.export_csv(
        session, principal, report, svc.make_filters(from_date, to_date, facility_id)
    )
    session.commit()  # the audit entry is saved before any file is returned
    return Response(
        content=result.body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{result.filename}"',
            "X-Export-Rows": str(result.rows),
            "X-Export-Truncated": "true" if result.truncated else "false",
            "Cache-Control": "no-store",
        },
    )
