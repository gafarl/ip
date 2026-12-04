"""Inventory and dispatch slice (phase 4a).

Decisions D8 to D12 are not yet answered by GBO; this migration applies the documented
safe defaults (docs/decisions/0007-inventory-dispatch-provisional-rules.md):
  D1 stock is counted per product variant in its sales unit; batches stay per product.
  D6 every stock adjustment is approved by someone other than the requester.
  D8 stock is reserved when a dispatch is created and issued when it is dispatched.

Changes:
 1. Batches: who created them and the quality decision.
 2. Stock movements: variant, direction (consistent with the movement type), unit.
 3. Reservations: variant, the dispatch line they hold stock for, release details.
 4. inventory.stock_adjustments: requested and approved corrections.
 5. Dispatches: status details, notes; dispatch lines: unit and line number;
    logistics.dispatch_status_history.
 6. Inventory and dispatch permissions with draft grants.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("inventory.read", "View facilities, batches, stock levels and the stock ledger"),
    ("inventory.facilities.manage", "Create and update facilities"),
    ("inventory.batches.manage", "Register batches"),
    ("inventory.batches.quality", "Release, quarantine or reject batches"),
    ("inventory.stock.receive", "Record stock receipts (opening stock, goods received)"),
    ("inventory.stock.transfer", "Transfer stock between facilities"),
    ("inventory.adjustments.request", "Request stock adjustments"),
    ("inventory.adjustments.approve", "Approve or reject stock adjustments"),
    ("logistics.dispatches.read", "View dispatches"),
    ("logistics.dispatches.manage", "Create, progress, dispatch and cancel dispatches"),
)

_ALL = tuple(code for code, _ in PERMISSIONS)
_READ = ("inventory.read", "logistics.dispatches.read")
# Existing module permissions newly granted here: finance approves adjustments, so it
# needs to open the Inventory module (matrix question 3, answered provisionally).
MODULE_GRANTS: dict[str, tuple[str, ...]] = {"finance": ("inventory.view",)}
# DRAFT grants, documented in docs/role-permission-matrix.md.
GRANTS: dict[str, tuple[str, ...]] = {
    "super_admin": _ALL,
    "executive": _READ,
    "auditor": _READ,
    "finance": (*_READ, "inventory.adjustments.approve"),
    "sales_manager": _READ,
    "sales_executive": _READ,
    "export_manager": _READ,
    "dispatch_logistics": (*_READ, "logistics.dispatches.manage"),
    "warehouse_operator": (
        *_READ,
        "inventory.batches.manage",
        "inventory.stock.receive",
        "inventory.stock.transfer",
        "inventory.adjustments.request",
        "logistics.dispatches.manage",
    ),
    "production_manager": (
        *_READ,
        "inventory.batches.manage",
        "inventory.batches.quality",
        "inventory.stock.receive",
        "inventory.adjustments.request",
        "inventory.adjustments.approve",
    ),
    "agronomist": ("inventory.read",),
    "technical_reviewer": ("inventory.read",),
}


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Batches ---------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE inventory.batches
            ADD COLUMN notes text,
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN quality_decided_by uuid REFERENCES core.employees(id),
            ADD COLUMN quality_decided_at timestamptz,
            ADD COLUMN quality_note text,
            ADD CONSTRAINT ck_batches_dates
                CHECK (expiry_date IS NULL OR manufactured_on IS NULL
                       OR expiry_date >= manufactured_on);
        CREATE INDEX ix_batches_created_by ON inventory.batches(created_by);
        CREATE INDEX ix_batches_quality_decided_by ON inventory.batches(quality_decided_by);
        CREATE INDEX ix_batches_number ON inventory.batches(lower(batch_number));
        """
    )

    # 2. Stock movements (append-only: only DDL here) --------------------------------
    op.execute(
        """
        ALTER TABLE inventory.stock_movements
            ADD COLUMN product_variant_id uuid REFERENCES products.product_variants(id),
            ADD COLUMN direction text NOT NULL CHECK (direction IN ('in','out')),
            ADD COLUMN unit text,
            ADD CONSTRAINT ck_stock_movements_direction CHECK (
                movement_type = 'adjustment'
                OR (direction = 'in'
                    AND movement_type IN ('receipt','transfer_in','production_in','return'))
                OR (direction = 'out'
                    AND movement_type IN ('issue','transfer_out','production_out'))
            );
        CREATE INDEX ix_stock_movements_variant ON inventory.stock_movements(product_variant_id);
        CREATE INDEX ix_stock_movements_balance
            ON inventory.stock_movements(facility_id, product_variant_id, batch_id);
        CREATE INDEX ix_stock_movements_reference
            ON inventory.stock_movements(reference_type, reference_id);
        CREATE INDEX ix_stock_movements_time ON inventory.stock_movements(occurred_at DESC);
        """
    )

    # 3. Dispatch lines first (reservations reference them) -------------------------
    op.execute(
        """
        ALTER TABLE logistics.dispatches
            ADD COLUMN notes text,
            ADD COLUMN dispatched_at timestamptz,
            ADD COLUMN dispatched_by uuid REFERENCES core.employees(id),
            ADD COLUMN cancelled_at timestamptz,
            ADD COLUMN cancel_reason text;
        CREATE INDEX ix_dispatches_dispatched_by ON logistics.dispatches(dispatched_by);
        CREATE INDEX ix_dispatches_status ON logistics.dispatches(status, created_at DESC);
        ALTER TABLE logistics.dispatch_items
            ADD COLUMN line_no integer,
            ADD COLUMN unit text;
        UPDATE logistics.dispatch_items SET line_no = 1 WHERE line_no IS NULL;
        ALTER TABLE logistics.dispatch_items ALTER COLUMN line_no SET NOT NULL,
            ADD CONSTRAINT uq_dispatch_items_line UNIQUE (dispatch_id, line_no);

        CREATE TABLE logistics.dispatch_status_history (
            id bigserial PRIMARY KEY,
            dispatch_id uuid NOT NULL REFERENCES logistics.dispatches(id) ON DELETE CASCADE,
            old_status text,
            new_status text NOT NULL,
            changed_by uuid REFERENCES core.employees(id),
            changed_at timestamptz NOT NULL DEFAULT now(),
            reason text
        );
        CREATE INDEX ix_dispatch_status_history_dispatch
            ON logistics.dispatch_status_history(dispatch_id, changed_at);
        CREATE INDEX ix_dispatch_status_history_changed_by
            ON logistics.dispatch_status_history(changed_by);
        """
    )

    # 4. Reservations ----------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE inventory.stock_reservations
            ADD COLUMN product_variant_id uuid REFERENCES products.product_variants(id),
            ADD COLUMN dispatch_item_id uuid REFERENCES logistics.dispatch_items(id),
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN closed_at timestamptz,
            ADD COLUMN close_reason text;
        CREATE INDEX ix_stock_reservations_variant
            ON inventory.stock_reservations(product_variant_id);
        CREATE UNIQUE INDEX uq_stock_reservations_dispatch_item
            ON inventory.stock_reservations(dispatch_item_id) WHERE status = 'active';
        CREATE INDEX ix_stock_reservations_dispatch_item
            ON inventory.stock_reservations(dispatch_item_id);
        CREATE INDEX ix_stock_reservations_created_by
            ON inventory.stock_reservations(created_by);
        CREATE INDEX ix_stock_reservations_active
            ON inventory.stock_reservations(facility_id, product_variant_id, batch_id)
            WHERE status = 'active';
        """
    )

    # 5. Adjustments -----------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE inventory.stock_adjustments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            adjustment_number text NOT NULL UNIQUE,
            facility_id uuid NOT NULL REFERENCES inventory.facilities(id),
            product_id uuid NOT NULL REFERENCES products.products(id),
            product_variant_id uuid NOT NULL REFERENCES products.product_variants(id),
            batch_id uuid REFERENCES inventory.batches(id),
            direction text NOT NULL CHECK (direction IN ('in','out')),
            quantity numeric(18,4) NOT NULL CHECK (quantity > 0),
            unit text,
            reason text NOT NULL,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','rejected','cancelled')),
            requested_by uuid NOT NULL REFERENCES core.employees(id),
            requested_at timestamptz NOT NULL DEFAULT now(),
            decided_by uuid REFERENCES core.employees(id),
            decided_at timestamptz,
            decision_note text,
            movement_id uuid REFERENCES inventory.stock_movements(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            row_version integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_adjustment_decision CHECK ((status = 'pending') = (decided_at IS NULL)),
            CONSTRAINT ck_adjustment_not_self
                CHECK (status <> 'approved' AND status <> 'rejected'
                       OR decided_by IS DISTINCT FROM requested_by),
            CONSTRAINT ck_adjustment_movement CHECK ((status = 'approved') = (movement_id IS NOT NULL))
        );
        CREATE INDEX ix_stock_adjustments_facility ON inventory.stock_adjustments(facility_id);
        CREATE INDEX ix_stock_adjustments_product ON inventory.stock_adjustments(product_id);
        CREATE INDEX ix_stock_adjustments_variant
            ON inventory.stock_adjustments(product_variant_id);
        CREATE INDEX ix_stock_adjustments_batch ON inventory.stock_adjustments(batch_id);
        CREATE INDEX ix_stock_adjustments_requested_by
            ON inventory.stock_adjustments(requested_by);
        CREATE INDEX ix_stock_adjustments_decided_by ON inventory.stock_adjustments(decided_by);
        CREATE INDEX ix_stock_adjustments_movement ON inventory.stock_adjustments(movement_id);
        CREATE INDEX ix_stock_adjustments_queue
            ON inventory.stock_adjustments(requested_at) WHERE status = 'pending';
        CREATE TRIGGER trg_stock_adjustments_touch BEFORE UPDATE
            ON inventory.stock_adjustments FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
        """
    )

    # 6. Permissions -----------------------------------------------------------------
    for code, description in PERMISSIONS:
        bind.execute(
            sa.text(
                "INSERT INTO security.permissions (code, description) "
                "VALUES (:code, :description) ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "description": description},
        )
    for role, permissions in (*GRANTS.items(), *MODULE_GRANTS.items()):
        for permission in permissions:
            bind.execute(
                sa.text(
                    "INSERT INTO security.role_permissions (role_id, permission_id) "
                    "SELECT r.id, p.id FROM security.roles r, security.permissions p "
                    "WHERE r.code = :role AND p.code = :permission ON CONFLICT DO NOTHING"
                ),
                {"role": role, "permission": permission},
            )


def downgrade() -> None:
    bind = op.get_bind()
    for role, permissions in MODULE_GRANTS.items():
        bind.execute(
            sa.text(
                "DELETE FROM security.role_permissions rp USING security.roles r, security.permissions p "
                "WHERE rp.role_id = r.id AND rp.permission_id = p.id "
                "AND r.code = :role AND p.code = ANY(:codes)"
            ),
            {"role": role, "codes": list(permissions)},
        )
    bind.execute(
        sa.text("DELETE FROM security.permissions WHERE code = ANY(:codes)"),
        {"codes": list(_ALL)},
    )
    op.execute(
        """
        DROP TABLE inventory.stock_adjustments;
        DROP INDEX inventory.ix_stock_reservations_active;
        DROP INDEX inventory.ix_stock_reservations_created_by;
        DROP INDEX inventory.ix_stock_reservations_dispatch_item;
        DROP INDEX inventory.uq_stock_reservations_dispatch_item;
        DROP INDEX inventory.ix_stock_reservations_variant;
        ALTER TABLE inventory.stock_reservations
            DROP COLUMN product_variant_id, DROP COLUMN dispatch_item_id,
            DROP COLUMN created_by, DROP COLUMN closed_at, DROP COLUMN close_reason;
        DROP TABLE logistics.dispatch_status_history;
        ALTER TABLE logistics.dispatch_items
            DROP CONSTRAINT uq_dispatch_items_line, DROP COLUMN line_no, DROP COLUMN unit;
        DROP INDEX logistics.ix_dispatches_status;
        DROP INDEX logistics.ix_dispatches_dispatched_by;
        ALTER TABLE logistics.dispatches
            DROP COLUMN notes, DROP COLUMN dispatched_at, DROP COLUMN dispatched_by,
            DROP COLUMN cancelled_at, DROP COLUMN cancel_reason;
        DROP INDEX inventory.ix_stock_movements_time;
        DROP INDEX inventory.ix_stock_movements_reference;
        DROP INDEX inventory.ix_stock_movements_balance;
        DROP INDEX inventory.ix_stock_movements_variant;
        ALTER TABLE inventory.stock_movements
            DROP CONSTRAINT ck_stock_movements_direction,
            DROP COLUMN product_variant_id, DROP COLUMN direction, DROP COLUMN unit;
        DROP INDEX inventory.ix_batches_number;
        DROP INDEX inventory.ix_batches_quality_decided_by;
        DROP INDEX inventory.ix_batches_created_by;
        ALTER TABLE inventory.batches
            DROP CONSTRAINT ck_batches_dates,
            DROP COLUMN notes, DROP COLUMN created_by, DROP COLUMN quality_decided_by,
            DROP COLUMN quality_decided_at, DROP COLUMN quality_note;
        """
    )
