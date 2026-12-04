"""BOMs, production orders, material issue, completion and QC tests (ADR 0010)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from gbo_api.modules.audit import service as audit
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.inventory.models import Batch, Facility
from gbo_api.modules.manufacturing import gate
from gbo_api.modules.manufacturing.models import (
    Bom,
    BomItem,
    MaterialIssue,
    ProductionOrder,
    QcTest,
)
from gbo_api.modules.manufacturing.schemas import (
    BomCreate,
    BomItemOut,
    BomOut,
    BomPatch,
    BomRetire,
    Genealogy,
    GenealogyInput,
    GenealogyOrderRef,
    MaterialIssueCreate,
    MaterialIssueOut,
    MaterialRequirement,
    ProductionCancel,
    ProductionCompletion,
    ProductionOrderCreate,
    ProductionOrderOut,
    QcSummary,
    QcTestCreate,
    QcTestOut,
)
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import ProductVariant
from gbo_api.modules.sales.schemas import QuantityIn
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import conflict, not_found
from gbo_api.shared.numbering import next_document_number
from gbo_api.shared.pagination import PageParams

READ = "manufacturing.read"
BOM_MANAGE = "manufacturing.boms.manage"
BOM_APPROVE = "manufacturing.boms.approve"
PRODUCTION = "manufacturing.production.manage"
QC_RECORD = "manufacturing.qc.record"
PRODUCTION_FACILITY_TYPES = ("manufacturing", "combined")


def _fmt(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _unit_check(variant: ProductVariant, q: QuantityIn, field: str) -> None:
    if q.unit is not None and q.unit != variant.sales_unit:
        raise stock.validation_error(f"{variant.sku} is counted in {variant.sales_unit}.", field)


# --- BOMs ------------------------------------------------------------------------------------
def _bom_snapshot(bom: Bom) -> dict[str, Any]:
    return {
        "version": bom.version,
        "status": bom.status,
        "output_variant_id": bom.output_variant_id,
        "output_qty": bom.output_qty,
        "items": [
            {"input_variant_id": i.input_variant_id, "input_qty": i.input_qty} for i in bom.items
        ],
    }


def boms_out(session: Session, rows: list[Bom]) -> list[BomOut]:
    variant_ids = {b.output_variant_id for b in rows} | {
        i.input_variant_id for b in rows for i in b.items
    }
    variants = {
        v.id: v
        for v in session.scalars(select(ProductVariant).where(ProductVariant.id.in_(variant_ids)))
    }
    people = docs.people_for(session, *(b.created_by for b in rows), *(b.approved_by for b in rows))
    out = []
    for b in rows:
        ov = variants[b.output_variant_id]
        out.append(
            BomOut(
                id=b.id,
                bom_version=b.version,
                status=b.status,  # type: ignore[arg-type]
                product_id=b.product_id,
                output_variant_id=ov.id,
                output_sku=ov.sku,
                output_name=f"{ov.product.product_name} — {ov.variant_name}",
                output_quantity=stock.qty(b.output_qty, ov.sales_unit),
                items=[
                    BomItemOut(
                        id=i.id,
                        line_no=i.line_no,
                        input_variant_id=i.input_variant_id,
                        sku=variants[i.input_variant_id].sku,
                        name=f"{variants[i.input_variant_id].product.product_name} — "
                        f"{variants[i.input_variant_id].variant_name}",
                        quantity=stock.qty(i.input_qty, variants[i.input_variant_id].sales_unit),
                    )
                    for i in b.items
                ],
                notes=b.notes,
                created_by=people.get(b.created_by) if b.created_by else None,
                approved_by=people.get(b.approved_by) if b.approved_by else None,
                approved_at=b.approved_at,
                retired_at=b.retired_at,
                created_at=b.created_at,
                version=b.row_version,
            )
        )
    return out


def get_bom(session: Session, bom_id: uuid.UUID, *, lock: bool = False) -> Bom:
    bom = session.get(Bom, bom_id, with_for_update=lock or None)
    if bom is None:
        raise not_found("BOM not found.")
    return bom


def list_boms(
    session: Session,
    page: PageParams,
    *,
    variant_id: uuid.UUID | None,
    status: list[str] | None,
) -> tuple[list[Bom], int]:
    query = select(Bom)
    if variant_id is not None:
        query = query.where(Bom.output_variant_id == variant_id)
    if status:
        query = query.where(Bom.status.in_(status))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Bom.created_at.desc(), Bom.id).offset(page.offset).limit(page.page_size)
    ).all()
    return list(rows), total


def _build_items(
    session: Session, output: ProductVariant, items: list[Any]
) -> list[tuple[ProductVariant, Decimal]]:
    seen: set[uuid.UUID] = set()
    built = []
    for index, item in enumerate(items):
        field = f"items[{index}]"
        variant = stock.load_variant(session, item.input_variant_id, f"{field}.input_variant_id")
        if variant.id == output.id:
            raise stock.validation_error("A BOM cannot consume its own output.", field)
        if variant.id in seen:
            raise stock.validation_error(f"{variant.sku} is listed twice.", field)
        seen.add(variant.id)
        _unit_check(variant, item.quantity, f"{field}.quantity.unit")
        built.append((variant, item.quantity.value))
    return built


def _set_items(bom: Bom, built: list[tuple[ProductVariant, Decimal]]) -> None:
    bom.items.clear()
    bom.items.extend(
        BomItem(
            line_no=n,
            input_product_id=v.product_id,
            input_variant_id=v.id,
            input_qty=q,
            input_uom=v.sales_unit,
        )
        for n, (v, q) in enumerate(built, start=1)
    )


def create_bom(session: Session, principal: Principal, data: BomCreate) -> Bom:
    output = stock.load_variant(session, data.output_variant_id, "output_variant_id")
    _unit_check(output, data.output_quantity, "output_quantity.unit")
    built = _build_items(session, output, data.items)
    count = session.scalar(select(func.count()).where(Bom.output_variant_id == output.id)) or 0
    bom = Bom(
        product_id=output.product_id,
        output_variant_id=output.id,
        version=f"v{count + 1}",
        output_qty=data.output_quantity.value,
        output_uom=output.sales_unit,
        status="draft",
        notes=data.notes,
        created_by=principal.employee_id,
    )
    _set_items(bom, built)
    session.add(bom)
    try:
        session.flush()
    except IntegrityError as exc:
        raise conflict("A BOM with that version was just created; retry.", "DUPLICATE_BOM") from exc
    audit.record(
        session,
        entity="manufacturing.boms",
        action="insert",
        record_id=bom.id,
        actor_employee_id=principal.employee_id,
        new=_bom_snapshot(bom),
    )
    return bom


def update_bom(
    session: Session, principal: Principal, bom_id: uuid.UUID, data: BomPatch, if_match: str | None
) -> Bom:
    bom = get_bom(session, bom_id, lock=True)
    check_if_match(if_match, bom.row_version)
    if bom.status != "draft":
        raise conflict("Only a draft BOM can be edited; approved BOMs are fixed.", "INVALID_STATUS")
    output = stock.load_variant(session, bom.output_variant_id)
    old = _bom_snapshot(bom)
    if data.output_quantity is not None:
        _unit_check(output, data.output_quantity, "output_quantity.unit")
        bom.output_qty = data.output_quantity.value
    if data.items is not None:
        built = _build_items(session, output, data.items)
        bom.items.clear()
        session.flush()  # delete the old lines before inserting lines with the same numbers
        _set_items(bom, built)
    if "notes" in data.model_fields_set:
        bom.notes = data.notes
    session.flush()
    audit.record(
        session,
        entity="manufacturing.boms",
        action="update",
        record_id=bom.id,
        actor_employee_id=principal.employee_id,
        old=old,
        new=_bom_snapshot(bom),
    )
    return bom


def approve_bom(
    session: Session, principal: Principal, bom_id: uuid.UUID, if_match: str | None
) -> Bom:
    bom = get_bom(session, bom_id, lock=True)
    check_if_match(if_match, bom.row_version)
    if bom.status != "draft":
        raise conflict(f"BOM is already {bom.status}.", "INVALID_STATUS")
    if bom.created_by == principal.employee_id:
        raise conflict("A BOM cannot be approved by its author.", "SELF_APPROVAL")
    bom.status = "approved"
    bom.approved_by = principal.employee_id
    bom.approved_at = datetime.now(UTC)
    session.flush()
    audit.record(
        session,
        entity="manufacturing.boms",
        action="status_change",
        record_id=bom.id,
        actor_employee_id=principal.employee_id,
        old={"status": "draft"},
        new={"status": "approved"},
    )
    return bom


def retire_bom(
    session: Session,
    principal: Principal,
    bom_id: uuid.UUID,
    data: BomRetire,
    if_match: str | None,
) -> Bom:
    bom = get_bom(session, bom_id, lock=True)
    check_if_match(if_match, bom.row_version)
    if bom.status != "approved":
        raise conflict("Only an approved BOM can be retired.", "INVALID_STATUS")
    bom.status = "retired"
    bom.retired_at = datetime.now(UTC)
    session.flush()
    audit.record(
        session,
        entity="manufacturing.boms",
        action="status_change",
        record_id=bom.id,
        actor_employee_id=principal.employee_id,
        old={"status": "approved"},
        new={"status": "retired"},
        reason=data.reason,
    )
    return bom


# --- production orders -----------------------------------------------------------------------
def get_order(
    session: Session,
    principal: Principal,
    order_id: uuid.UUID,
    *,
    lock: bool = False,
    permission: str = READ,
) -> ProductionOrder:
    order = session.get(ProductionOrder, order_id, with_for_update=lock or None)
    if order is None or not stock.facility_allowed(principal, permission, order.facility_id):
        raise not_found("Production order not found.")
    return order


def list_orders(
    session: Session,
    principal: Principal,
    page: PageParams,
    *,
    facility_id: uuid.UUID | None,
    status: list[str] | None,
    variant_id: uuid.UUID | None,
) -> tuple[list[ProductionOrder], int]:
    query = select(ProductionOrder).where(
        stock.facility_filter(principal, READ, ProductionOrder.facility_id)
    )
    if facility_id is not None:
        query = query.where(ProductionOrder.facility_id == facility_id)
    if status:
        query = query.where(ProductionOrder.status.in_(status))
    if variant_id is not None:
        query = query.where(ProductionOrder.output_variant_id == variant_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(ProductionOrder.created_at.desc(), ProductionOrder.id)
        .offset(page.offset)
        .limit(page.page_size)
    ).all()
    return list(rows), total


def required_quantity(bom: Bom, item: BomItem, planned: Decimal) -> Decimal:
    return (item.input_qty * planned / bom.output_qty).quantize(Decimal("0.0001"))


def orders_out(
    session: Session, rows: list[ProductionOrder], *, detail: bool = False
) -> list[ProductionOrderOut]:
    facilities = {
        f.id: f
        for f in session.scalars(
            select(Facility).where(Facility.id.in_({o.facility_id for o in rows}))
        )
    }
    boms = {
        b.id: b for b in session.scalars(select(Bom).where(Bom.id.in_({o.bom_id for o in rows})))
    }
    variants = {
        v.id: v
        for v in session.scalars(
            select(ProductVariant).where(
                ProductVariant.id.in_(
                    {o.output_variant_id for o in rows}
                    | {i.input_variant_id for b in boms.values() for i in b.items}
                )
            )
        )
    }
    batches = {
        b.id: b
        for b in session.scalars(
            select(Batch).where(
                Batch.id.in_({o.output_batch_id for o in rows if o.output_batch_id})
            )
        )
    }
    people = docs.people_for(
        session, *(o.created_by for o in rows), *(o.completed_by for o in rows)
    )
    issues_by_order: dict[uuid.UUID, list[MaterialIssue]] = defaultdict(list)
    batch_numbers: dict[uuid.UUID, str] = {}
    if detail:
        issues = list(
            session.scalars(
                select(MaterialIssue)
                .where(MaterialIssue.production_order_id.in_({o.id for o in rows}))
                .order_by(MaterialIssue.issued_at, MaterialIssue.id)
            )
        )
        for issue in issues:
            issues_by_order[issue.production_order_id].append(issue)
        batch_numbers = {
            b.id: b.batch_number
            for b in session.scalars(
                select(Batch).where(Batch.id.in_({i.batch_id for i in issues if i.batch_id}))
            )
        }
        people = {**people, **docs.people_for(session, *(i.issued_by for i in issues))}
    out = []
    for o in rows:
        v = variants[o.output_variant_id]
        bom = boms[o.bom_id]
        materials: list[MaterialRequirement] = []
        issue_out: list[MaterialIssueOut] = []
        if detail:
            issued_by_item: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
            for issue in issues_by_order[o.id]:
                issued_by_item[issue.bom_item_id] += issue.quantity
                iv = variants[issue.input_variant_id]
                issue_out.append(
                    MaterialIssueOut(
                        id=issue.id,
                        bom_item_id=issue.bom_item_id,
                        sku=iv.sku,
                        batch_id=issue.batch_id,
                        batch_number=batch_numbers.get(issue.batch_id) if issue.batch_id else None,
                        quantity=stock.qty(issue.quantity, iv.sales_unit),
                        issued_by=people.get(issue.issued_by) if issue.issued_by else None,
                        issued_at=issue.issued_at,
                        notes=issue.notes,
                    )
                )
            for item in bom.items:
                iv = variants[item.input_variant_id]
                materials.append(
                    MaterialRequirement(
                        bom_item_id=item.id,
                        line_no=item.line_no,
                        input_variant_id=iv.id,
                        sku=iv.sku,
                        name=f"{iv.product.product_name} — {iv.variant_name}",
                        required=stock.qty(
                            required_quantity(bom, item, o.planned_qty), iv.sales_unit
                        ),
                        issued=stock.qty(issued_by_item[item.id], iv.sales_unit),
                    )
                )
        batch = batches.get(o.output_batch_id) if o.output_batch_id else None
        out.append(
            ProductionOrderOut(
                id=o.id,
                production_order_number=o.production_number,
                status=o.status,  # type: ignore[arg-type]
                facility_id=o.facility_id,
                facility_name=facilities[o.facility_id].facility_name,
                bom_id=bom.id,
                bom_version=bom.version,
                product_id=o.output_product_id,
                variant_id=v.id,
                sku=v.sku,
                name=f"{v.product.product_name} — {v.variant_name}",
                planned_quantity=stock.qty(o.planned_qty, v.sales_unit),
                actual_output=stock.qty(o.actual_qty, v.sales_unit)
                if o.actual_qty is not None
                else None,
                output_batch_id=o.output_batch_id,
                output_batch_number=batch.batch_number if batch else None,
                planned_start=o.planned_start,
                planned_end=o.planned_end,
                completed_at=o.completed_at,
                cancel_reason=o.cancel_reason,
                notes=o.notes,
                created_by=people.get(o.created_by) if o.created_by else None,
                completed_by=people.get(o.completed_by) if o.completed_by else None,
                created_at=o.created_at,
                materials=materials,
                issues=issue_out,
                version=o.row_version,
            )
        )
    return out


def _order_snapshot(o: ProductionOrder) -> dict[str, Any]:
    return {
        "production_number": o.production_number,
        "status": o.status,
        "facility_id": o.facility_id,
        "bom_id": o.bom_id,
        "planned_qty": o.planned_qty,
        "actual_qty": o.actual_qty,
        "output_batch_id": o.output_batch_id,
    }


def create_order(
    session: Session, principal: Principal, data: ProductionOrderCreate
) -> ProductionOrder:
    facility = stock.require_facility(session, principal, PRODUCTION, data.facility_id)
    if facility.facility_type not in PRODUCTION_FACILITY_TYPES:
        raise stock.validation_error(
            f"{facility.facility_code} is not a manufacturing facility.", "facility_id"
        )
    bom = session.get(Bom, data.bom_id)
    if bom is None:
        raise stock.validation_error("BOM not found.", "bom_id")
    if bom.status != "approved":
        raise conflict(
            f"BOM {bom.version} is {bom.status}; only approved BOMs can be used.",
            "BOM_NOT_APPROVED",
        )
    variant = stock.load_variant(session, bom.output_variant_id)
    _unit_check(variant, data.planned_quantity, "planned_quantity.unit")
    order = ProductionOrder(
        production_number=next_document_number(session, "production_order", "PR"),
        facility_id=facility.id,
        bom_id=bom.id,
        output_product_id=variant.product_id,
        output_variant_id=variant.id,
        planned_qty=data.planned_quantity.value,
        status="planned",
        planned_start=data.planned_start,
        planned_end=data.planned_end,
        notes=data.notes,
        created_by=principal.employee_id,
    )
    session.add(order)
    session.flush()
    audit.record(
        session,
        entity="manufacturing.production_orders",
        action="insert",
        record_id=order.id,
        actor_employee_id=principal.employee_id,
        new=_order_snapshot(order),
    )
    return order


def _transition(
    session: Session,
    principal: Principal,
    order: ProductionOrder,
    new_status: str,
    *,
    reason: str | None = None,
) -> None:
    old = order.status
    order.status = new_status
    session.flush()
    audit.record(
        session,
        entity="manufacturing.production_orders",
        action="status_change",
        record_id=order.id,
        actor_employee_id=principal.employee_id,
        old={"status": old},
        new={"status": new_status},
        reason=reason,
    )


def release_order(
    session: Session, principal: Principal, order_id: uuid.UUID, if_match: str | None
) -> ProductionOrder:
    order = get_order(session, principal, order_id, lock=True, permission=PRODUCTION)
    check_if_match(if_match, order.row_version)
    if order.status != "planned":
        raise conflict(f"Production order is {order.status}, not planned.", "INVALID_STATUS")
    bom = get_bom(session, order.bom_id)
    if bom.status != "approved":
        raise conflict(
            f"BOM {bom.version} is {bom.status}; it can no longer be used.", "BOM_NOT_APPROVED"
        )
    order.released_by = principal.employee_id
    order.released_at = datetime.now(UTC)
    _transition(session, principal, order, "released")
    return order


def cancel_order(
    session: Session,
    principal: Principal,
    order_id: uuid.UUID,
    data: ProductionCancel,
    if_match: str | None,
) -> ProductionOrder:
    order = get_order(session, principal, order_id, lock=True, permission=PRODUCTION)
    check_if_match(if_match, order.row_version)
    if order.status not in ("planned", "released"):
        raise conflict(
            "Only planned or released orders can be cancelled; once materials are issued "
            "the order must be completed.",
            "INVALID_STATUS",
        )
    order.cancelled_at = datetime.now(UTC)
    order.cancel_reason = data.reason
    _transition(session, principal, order, "cancelled", reason=data.reason)
    return order


def issue_materials(
    session: Session, principal: Principal, order_id: uuid.UUID, data: MaterialIssueCreate
) -> ProductionOrder:
    order = get_order(session, principal, order_id, lock=True, permission=PRODUCTION)
    if order.status not in ("released", "in_progress"):
        raise conflict(
            f"Materials can only be issued to a released or in-progress order (this one is {order.status}).",
            "INVALID_STATUS",
        )
    bom = get_bom(session, order.bom_id)
    items = {i.id: i for i in bom.items}
    today = docs.today()
    resolved = []
    for index, line in enumerate(data.lines):
        field = f"lines[{index}]"
        item = items.get(line.bom_item_id)
        if item is None:
            raise stock.validation_error("Not a line of this order's BOM.", f"{field}.bom_item_id")
        variant = stock.load_variant(session, item.input_variant_id)
        _unit_check(variant, line.quantity, f"{field}.quantity.unit")
        batch = stock.resolve_batch(session, variant.product, line.batch_id, f"{field}.batch_id")
        if batch is not None and (problem := stock.batch_problem(batch, today)):
            raise conflict(problem, "BATCH_NOT_USABLE")
        resolved.append((line, item, variant, batch))
    stock.lock_many(session, {(order.facility_id, v.id) for _, _, v, _ in resolved})
    wanted: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = defaultdict(Decimal)
    for line, _, variant, batch in resolved:
        wanted[(variant.id, batch.id if batch else None)] += line.quantity.value
    for (variant_id, batch_id), needed in wanted.items():
        variant = next(v for _, _, v, _ in resolved if v.id == variant_id)
        batch = next(
            (
                b
                for _, _, v, b in resolved
                if v.id == variant_id and (b.id if b else None) == batch_id
            ),
            None,
        )
        have = stock.free(session, order.facility_id, variant_id, batch_id)
        if have < needed:
            raise stock.insufficient(needed, have, variant.sales_unit, variant.sku, batch)
    for line, item, variant, batch in resolved:
        movement = stock.post(
            session,
            principal,
            facility_id=order.facility_id,
            variant=variant,
            batch_id=batch.id if batch else None,
            movement_type="production_out",
            direction="out",
            quantity=line.quantity.value,
            reference_type="production_order",
            reference_id=order.id,
            notes=f"{order.production_number}" + (f" — {line.notes}" if line.notes else ""),
        )
        session.add(
            MaterialIssue(
                production_order_id=order.id,
                bom_item_id=item.id,
                input_variant_id=variant.id,
                batch_id=batch.id if batch else None,
                quantity=line.quantity.value,
                movement_id=movement.id,
                issued_by=principal.employee_id,
                notes=line.notes,
            )
        )
    session.flush()
    if order.status == "released":
        _transition(session, principal, order, "in_progress")
    else:
        session.flush()
    return order


def complete_order(
    session: Session,
    principal: Principal,
    order_id: uuid.UUID,
    data: ProductionCompletion,
) -> ProductionOrder:
    order = get_order(session, principal, order_id, lock=True, permission=PRODUCTION)
    if order.status != "in_progress":
        raise conflict(
            f"Only an in-progress order can be completed (this one is {order.status}); "
            "issue materials first.",
            "INVALID_STATUS",
        )
    bom = get_bom(session, order.bom_id)
    issued_rows = session.execute(
        select(MaterialIssue.bom_item_id, func.sum(MaterialIssue.quantity))
        .where(MaterialIssue.production_order_id == order.id)
        .group_by(MaterialIssue.bom_item_id)
    ).tuples()
    issued: dict[uuid.UUID, Decimal] = dict(issued_rows.all())
    missing = [str(i.line_no) for i in bom.items if not issued.get(i.id)]
    if missing:
        raise conflict(
            "No materials have been issued for BOM line(s) " + ", ".join(missing) + ".",
            "MATERIALS_NOT_ISSUED",
        )
    variant = stock.load_variant(session, order.output_variant_id)
    _unit_check(variant, data.actual_output, "actual_output.unit")
    batch: Batch | None = None
    if variant.product.is_batch_tracked:
        number = data.batch_number.upper()
        if session.scalar(
            select(Batch.id).where(
                Batch.product_id == variant.product_id, func.upper(Batch.batch_number) == number
            )
        ):
            raise conflict(f"Batch {number} already exists for {variant.sku}.", "DUPLICATE_BATCH")
        batch = Batch(
            product_id=variant.product_id,
            batch_number=number,
            manufacturing_facility_id=order.facility_id,
            manufactured_on=data.manufacture_date,
            expiry_date=data.expiry_date,
            notes=f"From {order.production_number}",
            quality_status="pending",
            created_by=principal.employee_id,
        )
        session.add(batch)
        try:
            session.flush()
        except IntegrityError as exc:
            raise conflict(f"Batch {number} already exists.", "DUPLICATE_BATCH") from exc
        audit.record(
            session,
            entity="inventory.batches",
            action="insert",
            record_id=batch.id,
            actor_employee_id=principal.employee_id,
            new={
                "product_id": variant.product_id,
                "batch_number": number,
                "production_order": order.production_number,
                "quality_status": "pending",
            },
        )
    stock.lock(session, order.facility_id, variant.id)
    stock.post(
        session,
        principal,
        facility_id=order.facility_id,
        variant=variant,
        batch_id=batch.id if batch else None,
        movement_type="production_in",
        direction="in",
        quantity=data.actual_output.value,
        reference_type="production_order",
        reference_id=order.id,
        notes=order.production_number + (f" — {data.notes}" if data.notes else ""),
    )
    order.actual_qty = data.actual_output.value
    order.output_batch_id = batch.id if batch else None
    order.completed_at = datetime.now(UTC)
    order.completed_by = principal.employee_id
    _transition(session, principal, order, "completed")
    return order


# --- QC --------------------------------------------------------------------------------------
def _get_batch(session: Session, batch_id: uuid.UUID) -> Batch:
    batch = session.get(Batch, batch_id)
    if batch is None:
        raise not_found("Batch not found.")
    return batch


def _test_out(t: QcTest, people: dict[uuid.UUID, Any], superseded: bool) -> QcTestOut:
    def num(v: Decimal | None) -> str | None:
        return _fmt(v) if v is not None else None

    return QcTestOut(
        id=t.id,
        batch_id=t.batch_id,
        production_order_id=t.production_order_id,
        parameter=t.parameter,
        unit=t.unit,
        spec_min=num(t.spec_min),
        spec_max=num(t.spec_max),
        result_value=num(t.result_value),
        result_text=t.result_text,
        outcome=t.outcome,  # type: ignore[arg-type]
        tested_by=people.get(t.tested_by),
        tested_at=t.tested_at,
        note=t.note,
        superseded=superseded,
    )


def record_test(
    session: Session, principal: Principal, batch_id: uuid.UUID, data: QcTestCreate
) -> QcTest:
    batch = _get_batch(session, batch_id)
    order = session.scalar(
        select(ProductionOrder).where(ProductionOrder.output_batch_id == batch.id)
    )
    test = QcTest(
        batch_id=batch.id,
        production_order_id=order.id if order else None,
        parameter=data.parameter,
        unit=data.unit,
        spec_min=data.spec_min,
        spec_max=data.spec_max,
        result_value=data.result_value,
        result_text=data.result_text,
        outcome=data.outcome,
        tested_by=principal.employee_id,
        note=data.note,
    )
    session.add(test)
    session.flush()
    audit.record(
        session,
        entity="manufacturing.qc_tests",
        action="insert",
        record_id=test.id,
        actor_employee_id=principal.employee_id,
        new={
            "batch_id": batch.id,
            "parameter": test.parameter,
            "outcome": test.outcome,
            "result_value": test.result_value,
        },
        reason=data.note,
    )
    return test


def qc_summary(session: Session, batch_id: uuid.UUID) -> QcSummary:
    batch = _get_batch(session, batch_id)
    tests = list(
        session.scalars(
            select(QcTest).where(QcTest.batch_id == batch.id).order_by(QcTest.tested_at, QcTest.id)
        )
    )
    people = docs.people_for(session, *(t.tested_by for t in tests))
    latest = {t.id for t in gate.latest_per_parameter(tests)}
    from_production = (
        session.scalar(
            select(ProductionOrder.id).where(ProductionOrder.output_batch_id == batch.id)
        )
        is not None
    )
    blockers: list[str] = []
    if from_production:
        if not tests:
            blockers.append("No QC tests recorded.")
        blockers += [
            f"{t.parameter}: latest result failed."
            for t in gate.latest_per_parameter(tests)
            if t.outcome != "pass"
        ]
    return QcSummary(
        batch_id=batch.id,
        batch_number=batch.batch_number,
        batch_status=batch.quality_status,
        from_production=from_production,
        tests=[_test_out(t, people, t.id not in latest) for t in reversed(tests)],
        ready_for_release=not blockers,
        blockers=blockers,
    )


# --- genealogy -------------------------------------------------------------------------------
def _order_ref(session: Session, order: ProductionOrder) -> GenealogyOrderRef:
    number = (
        session.scalar(select(Batch.batch_number).where(Batch.id == order.output_batch_id))
        if order.output_batch_id
        else None
    )
    return GenealogyOrderRef(
        id=order.id,
        production_order_number=order.production_number,
        status=order.status,
        output_batch_id=order.output_batch_id,
        output_batch_number=number,
    )


def genealogy(session: Session, batch_id: uuid.UUID) -> Genealogy:
    batch = _get_batch(session, batch_id)
    produced = session.scalar(
        select(ProductionOrder).where(ProductionOrder.output_batch_id == batch.id)
    )
    inputs: list[GenealogyInput] = []
    if produced is not None:
        for issue in session.scalars(
            select(MaterialIssue)
            .where(MaterialIssue.production_order_id == produced.id)
            .order_by(MaterialIssue.issued_at, MaterialIssue.id)
        ):
            variant = stock.load_variant(session, issue.input_variant_id)
            number = (
                session.scalar(select(Batch.batch_number).where(Batch.id == issue.batch_id))
                if issue.batch_id
                else None
            )
            inputs.append(
                GenealogyInput(
                    batch_id=issue.batch_id,
                    batch_number=number,
                    sku=variant.sku,
                    name=f"{variant.product.product_name} — {variant.variant_name}",
                    quantity=stock.qty(issue.quantity, variant.sales_unit),
                )
            )
    used_orders = session.scalars(
        select(ProductionOrder)
        .where(
            ProductionOrder.id.in_(
                select(MaterialIssue.production_order_id).where(MaterialIssue.batch_id == batch.id)
            )
        )
        .order_by(ProductionOrder.created_at, ProductionOrder.id)
    ).all()
    return Genealogy(
        batch_id=batch.id,
        batch_number=batch.batch_number,
        produced_by=_order_ref(session, produced) if produced else None,
        inputs=inputs,
        used_in=[_order_ref(session, o) for o in used_orders],
    )
