"""Dashboard figures and CSV reports over existing operational tables (ADR 0012).

Everything is a live read. A section is built only for a person holding that module's view
permission company-wide, so no total is made from records the person may not open.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.orm import Session

from gbo_api.modules.agronomy.models import FarmerCase, Recommendation
from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Organisation
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.inventory.models import Batch, Facility, StockMovement
from gbo_api.modules.logistics.models import DeliveryClaim, Dispatch, LogisticsIssue, Shipment
from gbo_api.modules.manufacturing.models import ProductionOrder, QcTest
from gbo_api.modules.reports.schemas import (
    Breakdown,
    BreakdownRow,
    Dashboard,
    Kpi,
    ReportInfo,
    Section,
)
from gbo_api.modules.sales.models import ProductVariant, SalesOrder
from gbo_api.shared.errors import ApiError, forbidden, not_found

VIEW = "command_centre.view"
REPORTS = "reports.view"
BUSINESS_TZ = ZoneInfo(
    "Asia/Kolkata"
)  # "today" and the default period follow the Indian business day
EXPORT_ROW_LIMIT = 5000
DEFAULT_DAYS = 30
EXPIRY_DAYS = 90

NOT_INCLUDED = [
    "Tally-imported accounting snapshots (invoiced value, receipts, outstanding): see Finance & Tally. "
    "They are not mixed into these operational figures.",
    "Estimates and forecasts: every figure is a count or sum of recorded actuals.",
]
STATUS_NOTE = (
    "Draft KPI definitions (ADR 0012), not yet signed off by management. "
    "Figures are read live when the page loads."
)

# section key -> (title, module view permission, report key)
SECTIONS: dict[str, tuple[str, str, str]] = {
    "sales": ("Sales", "sales.view", "sales-orders"),
    "stock": ("Stock", "inventory.view", "stock"),
    "dispatch": ("Dispatch and claims", "logistics.view", "claims"),
    "production": ("Production and QC", "manufacturing.view", "production"),
    "agronomy": ("Agronomy review queue", "agronomy.view", "agronomy-review"),
}


@dataclass(frozen=True)
class Filters:
    from_date: date
    to_date: date
    facility_id: uuid.UUID | None

    def start(self) -> datetime:
        return datetime.combine(self.from_date, datetime.min.time(), tzinfo=BUSINESS_TZ)

    def end(self) -> datetime:  # exclusive
        return datetime.combine(
            self.to_date + timedelta(days=1), datetime.min.time(), tzinfo=BUSINESS_TZ
        )


def make_filters(
    from_date: date | None, to_date: date | None, facility_id: uuid.UUID | None
) -> Filters:
    today = datetime.now(BUSINESS_TZ).date()
    end = to_date or today
    start = from_date or end - timedelta(days=DEFAULT_DAYS)
    if start > end:
        raise ApiError(422, "VALIDATION_ERROR", "from_date must not be after to_date.")
    if (end - start).days > 800:
        raise ApiError(422, "VALIDATION_ERROR", "The period is limited to about two years.")
    return Filters(start, end, facility_id)


def can_see(principal: Principal, key: str) -> bool:
    return principal.has_company_scope(SECTIONS[key][1])


def _count_by(session: Session, query: Select[Any]) -> list[BreakdownRow]:
    return [BreakdownRow(label=str(label), count=int(n)) for label, n in session.execute(query)]


def _n(session: Session, query: Select[Any]) -> int:
    return int(session.scalar(query) or 0)


def _kpi(key: str, label: str, value: object, definition: str) -> Kpi:
    return Kpi(key=key, label=label, value=str(value), definition=definition)


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


# --- sections --------------------------------------------------------------------------------
def _sales(session: Session, f: Filters, now: datetime) -> Section:
    in_period = and_(SalesOrder.order_date >= f.from_date, SalesOrder.order_date <= f.to_date)
    counted = and_(in_period, SalesOrder.status.not_in(("draft", "cancelled")))
    orders = _n(session, select(func.count()).select_from(SalesOrder).where(counted))
    values = session.execute(
        select(SalesOrder.currency_code, func.coalesce(func.sum(SalesOrder.grand_total), 0))
        .where(counted)
        .group_by(SalesOrder.currency_code)
        .order_by(SalesOrder.currency_code)
    ).all()
    awaiting = _n(
        session,
        select(func.count()).select_from(SalesOrder).where(SalesOrder.status == "pending_approval"),
    )
    kpis = [
        _kpi(
            "orders",
            "Orders in period",
            orders,
            "Orders dated in the period, excluding draft and cancelled.",
        )
    ]
    for currency, total in values:
        kpis.append(
            _kpi(
                f"order_value_{str(currency).lower()}",
                f"Order value ({currency})",
                _money(Decimal(total)),
                "Sum of order totals (booked value, not invoiced value).",
            )
        )
    kpis.append(
        _kpi(
            "awaiting_approval",
            "Orders awaiting approval",
            awaiting,
            "Orders in pending_approval, any date.",
        )
    )
    by_status = _count_by(
        session,
        select(SalesOrder.status, func.count())
        .where(in_period)
        .group_by(SalesOrder.status)
        .order_by(SalesOrder.status),
    )
    return Section(
        key="sales",
        title="Sales",
        source="sales.sales_orders (operational)",
        scope="All customers, all territories",
        as_of=now,
        kpis=kpis,
        breakdowns=[Breakdown(title="Orders in period by status", rows=by_status)],
        report="sales-orders",
    )


def _stock_batches(session: Session, f: Filters) -> Select[Any]:
    """Batch ids with a positive on-hand balance (optionally at one facility)."""
    signed = func.sum(
        case(
            (StockMovement.direction == "in", StockMovement.quantity), else_=-StockMovement.quantity
        )
    )
    query = select(StockMovement.batch_id).where(StockMovement.batch_id.is_not(None))
    if f.facility_id:
        query = query.where(StockMovement.facility_id == f.facility_id)
    return query.group_by(StockMovement.batch_id).having(signed > 0)


def _stock(session: Session, f: Filters, now: datetime) -> Section:
    where = [StockMovement.facility_id == f.facility_id] if f.facility_id else []
    per_variant: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = defaultdict(Decimal)
    reserved = Decimal(0)
    for b in stock.balances(session, where):
        per_variant[(b.facility_id, b.variant_id)] += b.on_hand
        reserved += b.reserved
    with_stock = sum(1 for v in per_variant.values() if v > 0)
    held = _stock_batches(session, f).scalar_subquery()
    today = now.astimezone(BUSINESS_TZ).date()
    unreleased = _count_by(
        session,
        select(Batch.quality_status, func.count())
        .where(Batch.id.in_(held), Batch.quality_status != "released")
        .group_by(Batch.quality_status)
        .order_by(Batch.quality_status),
    )
    expiring = _n(
        session,
        select(func.count())
        .select_from(Batch)
        .where(Batch.id.in_(held), Batch.expiry_date <= today + timedelta(days=EXPIRY_DAYS)),
    )
    return Section(
        key="stock",
        title="Stock",
        source="inventory.stock_movements, stock_reservations, batches (operational)",
        scope="All facilities" if not f.facility_id else "One facility",
        as_of=now,
        kpis=[
            _kpi(
                "variants_with_stock",
                "Variant and facility pairs with stock",
                with_stock,
                "Pairs with an on-hand total above zero. Quantities are not added across products: units differ.",
            ),
            _kpi(
                "reserved_lines",
                "Active reservation total (mixed units)",
                f"{reserved.normalize():f}",
                "Sum of active reservations. Shown for scale only; units differ by product.",
            ),
            _kpi(
                "batches_expiring",
                f"Batches with stock expiring within {EXPIRY_DAYS} days",
                expiring,
                "Batches with stock on hand and an expiry date within 90 days, or already past.",
            ),
        ],
        breakdowns=[Breakdown(title="Batches with stock that are not released", rows=unreleased)],
        report="stock",
    )


def _dispatch(session: Session, f: Filters, now: datetime) -> Section:
    d_query = select(Dispatch.status, func.count()).where(
        Dispatch.created_at >= f.start(), Dispatch.created_at < f.end()
    )
    if f.facility_id:
        d_query = d_query.where(Dispatch.facility_id == f.facility_id)
    dispatches = _count_by(session, d_query.group_by(Dispatch.status).order_by(Dispatch.status))
    trouble = _n(
        session,
        select(func.count())
        .select_from(Shipment)
        .where(Shipment.status.in_(("delayed", "exception"))),
    )
    open_claims = and_(DeliveryClaim.status.not_in(("approved", "rejected", "closed")))
    claim_n = _n(session, select(func.count()).select_from(DeliveryClaim).where(open_claims))
    claim_amount = Decimal(
        session.scalar(
            select(func.coalesce(func.sum(DeliveryClaim.claimed_amount), 0)).where(
                open_claims, DeliveryClaim.currency_code == "INR"
            )
        )
        or 0
    )
    issues = _n(
        session,
        select(func.count())
        .select_from(LogisticsIssue)
        .where(LogisticsIssue.status.not_in(("resolved", "closed"))),
    )
    return Section(
        key="dispatch",
        title="Dispatch and claims",
        source="logistics.dispatches, shipments, delivery_claims, logistics_issues (operational)",
        scope="All facilities" if not f.facility_id else "Dispatches at one facility",
        as_of=now,
        kpis=[
            _kpi(
                "shipments_in_trouble",
                "Shipments delayed or in exception",
                trouble,
                "Shipments in delayed or exception, any date, all facilities.",
            ),
            _kpi(
                "open_claims",
                "Open claims",
                claim_n,
                "Claims not approved, rejected or closed, any date.",
            ),
            _kpi(
                "open_claims_inr",
                "Claimed amount in open claims (INR)",
                _money(claim_amount),
                "Sum of claimed amounts of open claims in INR. A claim is not a loss until decided.",
            ),
            _kpi(
                "open_issues",
                "Open logistics issues",
                issues,
                "Issues not resolved or closed, any date.",
            ),
        ],
        breakdowns=[Breakdown(title="Dispatches created in period by status", rows=dispatches)],
        report="claims",
    )


def _production(session: Session, f: Filters, now: datetime) -> Section:
    created = and_(ProductionOrder.created_at >= f.start(), ProductionOrder.created_at < f.end())
    p_query = select(ProductionOrder.status, func.count()).where(created)
    completed_where = [
        ProductionOrder.completed_at >= f.start(),
        ProductionOrder.completed_at < f.end(),
    ]
    if f.facility_id:
        p_query = p_query.where(ProductionOrder.facility_id == f.facility_id)
        completed_where.append(ProductionOrder.facility_id == f.facility_id)
    by_status = _count_by(
        session, p_query.group_by(ProductionOrder.status).order_by(ProductionOrder.status)
    )
    completed = _n(
        session, select(func.count()).select_from(ProductionOrder).where(*completed_where)
    )
    awaiting_qc = _n(
        session,
        select(func.count())
        .select_from(Batch)
        .where(
            Batch.quality_status == "pending",
            Batch.id.in_(
                select(ProductionOrder.output_batch_id).where(
                    ProductionOrder.output_batch_id.is_not(None)
                )
            ),
        ),
    )
    failed = _n(
        session,
        select(func.count())
        .select_from(QcTest)
        .where(QcTest.outcome == "fail", QcTest.tested_at >= f.start(), QcTest.tested_at < f.end()),
    )
    return Section(
        key="production",
        title="Production and QC",
        source="manufacturing.production_orders, qc_tests, inventory.batches (operational)",
        scope="All facilities" if not f.facility_id else "One facility",
        as_of=now,
        kpis=[
            _kpi(
                "completed",
                "Production orders completed in period",
                completed,
                "Count of orders completed in the period. Quantities are not summed: units differ.",
            ),
            _kpi(
                "awaiting_qc",
                "Production batches awaiting QC release",
                awaiting_qc,
                "Batches made in production still in pending quality status, any date.",
            ),
            _kpi(
                "failed_tests",
                "Failed QC tests in period",
                failed,
                "QC tests with outcome fail. A later passing test of the same parameter does not remove it.",
            ),
        ],
        breakdowns=[
            Breakdown(title="Production orders created in period by status", rows=by_status)
        ],
        report="production",
    )


def _agronomy(session: Session, f: Filters, now: datetime) -> Section:
    pending = and_(Recommendation.review_status == "pending_review")
    n = _n(session, select(func.count()).select_from(Recommendation).where(pending))
    oldest = session.scalar(select(func.min(Recommendation.recommended_at)).where(pending))
    age = f"{(now - oldest).days} days" if oldest else "none waiting"
    cases = _count_by(
        session,
        select(FarmerCase.status, func.count())
        .where(FarmerCase.status != "closed")
        .group_by(FarmerCase.status)
        .order_by(FarmerCase.status),
    )
    return Section(
        key="agronomy",
        title="Agronomy review queue",
        source="agronomy.case_recommendations, farmer_cases (operational)",
        scope="All cases. Counts and ages only: no farmer, farm or advice details.",
        as_of=now,
        kpis=[
            _kpi(
                "pending_review",
                "Recommendations awaiting review",
                n,
                "Recommendations in pending_review. None of them may be passed on to a farmer.",
            ),
            _kpi(
                "oldest_pending",
                "Oldest waiting",
                age,
                "Whole days since the oldest pending recommendation was written.",
            ),
        ],
        breakdowns=[Breakdown(title="Cases that are not closed, by status", rows=cases)],
        report="agronomy-review",
    )


_BUILDERS: dict[str, Callable[[Session, Filters, datetime], Section]] = {
    "sales": _sales,
    "stock": _stock,
    "dispatch": _dispatch,
    "production": _production,
    "agronomy": _agronomy,
}


def dashboard(session: Session, principal: Principal, f: Filters) -> Dashboard:
    now = datetime.now(UTC)
    sections: list[Section] = []
    omitted: list[str] = []
    for key, (title, _perm, _report) in SECTIONS.items():
        if can_see(principal, key):
            sections.append(_BUILDERS[key](session, f, now))
        else:
            omitted.append(title)
    return Dashboard(
        from_date=f.from_date,
        to_date=f.to_date,
        facility_id=f.facility_id,
        generated_at=now,
        sections=sections,
        omitted_sections=omitted,
        not_included=NOT_INCLUDED,
        status_note=STATUS_NOTE,
    )


# --- CSV reports -----------------------------------------------------------------------------
Rows = tuple[list[str], list[list[object]]]


def _sales_rows(session: Session, f: Filters) -> Rows:
    name = func.coalesce(Organisation.display_name, Organisation.legal_name)
    query = (
        select(SalesOrder, name)
        .join(Organisation, Organisation.id == SalesOrder.organisation_id)
        .where(SalesOrder.order_date >= f.from_date, SalesOrder.order_date <= f.to_date)
        .order_by(SalesOrder.order_date, SalesOrder.order_number)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    cols = ["order_number", "order_date", "status", "customer", "currency", "grand_total"]
    return cols, [
        [o.order_number, o.order_date, o.status, customer, o.currency_code, o.grand_total]
        for o, customer in session.execute(query)
    ]


def _stock_rows(session: Session, f: Filters) -> Rows:
    where = [StockMovement.facility_id == f.facility_id] if f.facility_id else []
    balances = stock.balances(session, where)
    facilities = {x.id: x.facility_code for x in session.scalars(select(Facility))}
    variants = {x.id: x.sku for x in session.scalars(select(ProductVariant))}
    batches = {x.id: x for x in session.scalars(select(Batch))}
    cols = [
        "facility",
        "sku",
        "batch_number",
        "quality_status",
        "expiry_date",
        "on_hand",
        "reserved",
    ]
    rows: list[list[object]] = []
    for b in sorted(balances, key=lambda x: (str(x.facility_id), str(x.variant_id))):
        batch = batches.get(b.batch_id) if b.batch_id else None
        rows.append(
            [
                facilities.get(b.facility_id, ""),
                variants.get(b.variant_id, ""),
                batch.batch_number if batch else "",
                batch.quality_status if batch else "",
                batch.expiry_date if batch and batch.expiry_date else "",
                f"{b.on_hand.normalize():f}",
                f"{b.reserved.normalize():f}",
            ]
        )
        if len(rows) > EXPORT_ROW_LIMIT:
            break
    return cols, rows


def _claims_rows(session: Session, f: Filters) -> Rows:
    now = datetime.now(UTC)
    query = (
        select(DeliveryClaim)
        .where(DeliveryClaim.created_at >= f.start(), DeliveryClaim.created_at < f.end())
        .order_by(DeliveryClaim.created_at, DeliveryClaim.claim_number)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    cols = [
        "claim_number",
        "claim_type",
        "status",
        "claimed_amount",
        "currency",
        "created_at",
        "age_days",
    ]
    return cols, [
        [
            c.claim_number,
            c.claim_type,
            c.status,
            c.claimed_amount if c.claimed_amount is not None else "",
            c.currency_code,
            c.created_at.isoformat(),
            (now - c.created_at).days,
        ]
        for c in session.scalars(query)
    ]


def _production_rows(session: Session, f: Filters) -> Rows:
    query = (
        select(ProductionOrder, Facility.facility_code)
        .join(Facility, Facility.id == ProductionOrder.facility_id)
        .where(ProductionOrder.created_at >= f.start(), ProductionOrder.created_at < f.end())
        .order_by(ProductionOrder.created_at, ProductionOrder.production_number)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    if f.facility_id:
        query = query.where(ProductionOrder.facility_id == f.facility_id)
    cols = [
        "production_number",
        "status",
        "facility",
        "planned_qty",
        "actual_qty",
        "created_at",
        "completed_at",
    ]
    return cols, [
        [
            p.production_number,
            p.status,
            code,
            p.planned_qty,
            p.actual_qty if p.actual_qty is not None else "",
            p.created_at.isoformat(),
            p.completed_at.isoformat() if p.completed_at else "",
        ]
        for p, code in session.execute(query)
    ]


def _agronomy_rows(session: Session, f: Filters) -> Rows:
    now = datetime.now(UTC)
    query = (
        select(FarmerCase.case_number, FarmerCase.crop, Recommendation)
        .join(FarmerCase, FarmerCase.id == Recommendation.farmer_case_id)
        .where(Recommendation.review_status == "pending_review")
        .order_by(Recommendation.recommended_at)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    cols = ["case_number", "crop", "written_at", "age_days", "ai_labelled"]
    return cols, [
        [number, crop, r.recommended_at.isoformat(), (now - r.recommended_at).days, r.ai_generated]
        for number, crop, r in session.execute(query)
    ]


def _expiring_rows(session: Session, f: Filters) -> Rows:
    today = datetime.now(BUSINESS_TZ).date()
    cutoff = today + timedelta(days=EXPIRY_DAYS)
    where = [StockMovement.facility_id == f.facility_id] if f.facility_id else []
    facilities = {x.id: x.facility_code for x in session.scalars(select(Facility))}
    variants = {x.id: x.sku for x in session.scalars(select(ProductVariant))}
    batches = {x.id: x for x in session.scalars(select(Batch).where(Batch.expiry_date <= cutoff))}
    cols = [
        "batch_number",
        "sku",
        "facility",
        "expiry_date",
        "days_to_expiry",
        "quality_status",
        "on_hand",
    ]
    found: list[tuple[date, list[object]]] = []
    for b in stock.balances(session, where):
        batch = batches.get(b.batch_id) if b.batch_id else None
        if batch is None or batch.expiry_date is None or b.on_hand <= 0:
            continue
        found.append(
            (
                batch.expiry_date,
                [
                    batch.batch_number,
                    variants.get(b.variant_id, ""),
                    facilities.get(b.facility_id, ""),
                    batch.expiry_date,
                    (batch.expiry_date - today).days,
                    batch.quality_status,
                    f"{b.on_hand.normalize():f}",
                ],
            )
        )
    found.sort(key=lambda x: (x[0], str(x[1][0]), str(x[1][2])))
    return cols, [row for _d, row in found[: EXPORT_ROW_LIMIT + 1]]


def _issues_rows(session: Session, f: Filters) -> Rows:
    now = datetime.now(UTC)
    query = (
        select(LogisticsIssue, Shipment.shipment_number, Shipment.status)
        .join(Shipment, Shipment.id == LogisticsIssue.shipment_id)
        .where(LogisticsIssue.reported_at >= f.start(), LogisticsIssue.reported_at < f.end())
        .order_by(LogisticsIssue.reported_at, Shipment.shipment_number)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    cols = [
        "shipment_number",
        "shipment_status",
        "issue_type",
        "severity",
        "status",
        "reported_at",
        "age_days",
    ]
    return cols, [
        [
            number,
            shipment_status,
            i.issue_type,
            i.severity,
            i.status,
            i.reported_at.isoformat(),
            (now - i.reported_at).days,
        ]
        for i, number, shipment_status in session.execute(query)
    ]


def _qc_rows(session: Session, f: Filters) -> Rows:
    query = (
        select(QcTest, Batch.batch_number)
        .join(Batch, Batch.id == QcTest.batch_id)
        .where(QcTest.tested_at >= f.start(), QcTest.tested_at < f.end())
        .order_by(QcTest.tested_at, Batch.batch_number, QcTest.parameter)
        .limit(EXPORT_ROW_LIMIT + 1)
    )
    cols = [
        "batch_number",
        "parameter",
        "unit",
        "spec_min",
        "spec_max",
        "result_value",
        "outcome",
        "tested_at",
    ]

    def blank(v: object) -> object:
        return "" if v is None else v

    return cols, [
        [
            number,
            t.parameter,
            blank(t.unit),
            blank(t.spec_min),
            blank(t.spec_max),
            blank(t.result_value),
            t.outcome,
            t.tested_at.isoformat(),
        ]
        for t, number in session.execute(query)
    ]


_REPORTS: dict[str, tuple[str, str, str, list[str], Callable[[Session, Filters], Rows]]] = {
    "sales-orders": (
        "sales",
        "Sales orders",
        "One row per order dated in the period, with status and total.",
        ["from_date", "to_date"],
        _sales_rows,
    ),
    "stock": (
        "stock",
        "Stock balances",
        "On-hand and reserved quantity per facility, variant and batch, as of now.",
        ["facility_id"],
        _stock_rows,
    ),
    "expiring-batches": (
        "stock",
        "Batches nearing expiry",
        "Batches with stock on hand and an expiry date within 90 days or already past, as of now.",
        ["facility_id"],
        _expiring_rows,
    ),
    "claims": (
        "dispatch",
        "Delivery claims",
        "One row per claim raised in the period, with status and age.",
        ["from_date", "to_date"],
        _claims_rows,
    ),
    "logistics-issues": (
        "dispatch",
        "Logistics issues",
        "One row per issue reported in the period, with shipment, severity, status and age. No description text.",
        ["from_date", "to_date"],
        _issues_rows,
    ),
    "production": (
        "production",
        "Production orders",
        "One row per production order created in the period.",
        ["from_date", "to_date", "facility_id"],
        _production_rows,
    ),
    "qc-tests": (
        "production",
        "QC test results",
        "One row per QC test recorded in the period, with specification, result and outcome.",
        ["from_date", "to_date"],
        _qc_rows,
    ),
    "agronomy-review": (
        "agronomy",
        "Recommendations awaiting review",
        "Case number, crop and age only. No farmer, farm or advice details.",
        [],
        _agronomy_rows,
    ),
}


def available_reports(principal: Principal) -> list[ReportInfo]:
    if not principal.has_permission(REPORTS):
        return []
    return [
        ReportInfo(key=key, title=title, description=desc, filters=filters)
        for key, (section, title, desc, filters, _fn) in _REPORTS.items()
        if can_see(principal, section)
    ]


def _safe(value: object) -> object:
    """Stop a spreadsheet running text as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@dataclass(frozen=True)
class Export:
    body: bytes
    filename: str
    rows: int
    truncated: bool


def export_csv(session: Session, principal: Principal, report: str, f: Filters) -> Export:
    entry = _REPORTS.get(report)
    if entry is None:
        raise not_found("Unknown report.")
    section = entry[0]
    if not can_see(principal, section):
        raise forbidden()
    columns, rows = entry[4](session, f)
    truncated = len(rows) > EXPORT_ROW_LIMIT
    rows = rows[:EXPORT_ROW_LIMIT]
    now = datetime.now(UTC)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    filters: dict[str, object] = {
        "from_date": f.from_date.isoformat(),
        "to_date": f.to_date.isoformat(),
    }
    if f.facility_id:
        filters["facility_id"] = str(f.facility_id)
    writer.writerow(["report", entry[1], "as_of", now.isoformat(), "draft definitions (ADR 0012)"])
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_safe(v) for v in row])
    if truncated:
        writer.writerow([f"TRUNCATED at {EXPORT_ROW_LIMIT} rows: narrow the filters"])
    audit.record(
        session,
        entity="reports.exports",
        action="access",
        record_id=None,
        actor_employee_id=principal.employee_id,
        new={"report": report, "filters": filters, "rows": len(rows), "truncated": truncated},
    )
    return Export(
        body=b"\xef\xbb\xbf" + out.getvalue().encode(),
        filename=f"gbo-{report}-{now.strftime('%Y%m%d-%H%M')}.csv",
        rows=len(rows),
        truncated=truncated,
    )
