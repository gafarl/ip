"""Quality release gate for production batches (ADR 0010).

Kept free of inventory-service imports so the inventory module can call it when a batch
is released. Batches that did not come from a production order (receipts, opening stock)
are not affected.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from gbo_api.modules.manufacturing.models import ProductionOrder, QcTest
from gbo_api.shared.errors import conflict


def latest_per_parameter(tests: list[QcTest]) -> list[QcTest]:
    latest: dict[str, QcTest] = {}
    for test in sorted(tests, key=lambda t: (t.tested_at, str(t.id))):
        latest[test.parameter.casefold()] = test
    return sorted(latest.values(), key=lambda t: t.parameter.casefold())


def check_release(session: Session, batch_id: uuid.UUID, releaser_id: uuid.UUID | None) -> None:
    order = session.scalar(
        select(ProductionOrder).where(ProductionOrder.output_batch_id == batch_id)
    )
    if order is None:
        return
    tests = list(session.scalars(select(QcTest).where(QcTest.batch_id == batch_id)))
    if not tests:
        raise conflict(
            f"Batch from {order.production_number} needs at least one passing QC test "
            "before it can be released.",
            "QC_REQUIRED",
        )
    failing = [t.parameter for t in latest_per_parameter(tests) if t.outcome != "pass"]
    if failing:
        raise conflict(
            "Latest QC result has not passed for: " + ", ".join(failing) + ".",
            "QC_FAILED",
            details={"parameters": failing},
        )
    if releaser_id is not None and order.completed_by == releaser_id:
        raise conflict(
            "The person who completed the production order cannot release its batch.",
            "SELF_RELEASE",
        )
