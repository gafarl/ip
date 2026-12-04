"""Manufacturing and quality control slice (phase 6a).

Provisional rules (docs/decisions/0010-manufacturing-qc-provisional-rules.md):
  * BOMs and production are per product variant, in the variant's sales unit (D1).
  * A BOM is approved by someone other than its author.
  * Output batches start `pending`; a production batch can only be released after QC tests
    pass and by someone other than the person who completed the production order.
  * QC limits are entered per test; GBO has not supplied specifications.

Changes:
 1. manufacturing.boms / bom_items: variants, author, approver, versioning.
 2. manufacturing.production_orders: variant, output batch, who/when per step.
 3. manufacturing.production_material_issues: materials issued to an order (ledger-linked).
 4. manufacturing.qc_tests: append-only test results per batch.
 5. Manufacturing permissions with draft grants.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("manufacturing.read", "View BOMs, production orders, QC tests and batch genealogy"),
    ("manufacturing.boms.manage", "Create and edit draft BOMs; retire BOMs"),
    ("manufacturing.boms.approve", "Approve BOMs written by someone else"),
    (
        "manufacturing.production.manage",
        "Plan, release, issue materials to, complete and cancel production orders",
    ),
    ("manufacturing.qc.record", "Record QC test results on batches"),
)
_ALL = tuple(code for code, _ in PERMISSIONS)
_READ = ("manufacturing.read",)
# DRAFT grants, documented in docs/role-permission-matrix.md.
GRANTS: dict[str, tuple[str, ...]] = {
    "super_admin": _ALL,
    "executive": _READ,
    "auditor": _READ,
    "production_manager": (
        *_READ,
        "manufacturing.boms.manage",
        "manufacturing.production.manage",
        "manufacturing.qc.record",
    ),
    "technical_reviewer": (*_READ, "manufacturing.boms.approve", "manufacturing.qc.record"),
    "warehouse_operator": _READ,
}


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(
        """
        ALTER TABLE manufacturing.boms
            ADD COLUMN output_variant_id uuid REFERENCES products.product_variants(id),
            ADD COLUMN notes text,
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN approved_by uuid REFERENCES core.employees(id),
            ADD COLUMN approved_at timestamptz,
            ADD COLUMN retired_at timestamptz,
            ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_boms_not_self_approved
                CHECK (approved_by IS NULL OR approved_by IS DISTINCT FROM created_by),
            ADD CONSTRAINT ck_boms_approval
                CHECK ((status = 'draft') = (approved_at IS NULL));
        CREATE INDEX ix_boms_output_variant ON manufacturing.boms(output_variant_id);
        CREATE INDEX ix_boms_created_by ON manufacturing.boms(created_by);
        CREATE INDEX ix_boms_approved_by ON manufacturing.boms(approved_by);

        ALTER TABLE manufacturing.bom_items
            ADD COLUMN input_variant_id uuid REFERENCES products.product_variants(id),
            ADD COLUMN line_no integer NOT NULL DEFAULT 1,
            ADD CONSTRAINT uq_bom_items_line UNIQUE (bom_id, line_no);
        CREATE INDEX ix_bom_items_input_variant ON manufacturing.bom_items(input_variant_id);

        ALTER TABLE manufacturing.production_orders
            ADD COLUMN output_variant_id uuid REFERENCES products.product_variants(id),
            ADD COLUMN output_batch_id uuid REFERENCES inventory.batches(id),
            ADD COLUMN planned_end timestamptz,
            ADD COLUMN notes text,
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN released_by uuid REFERENCES core.employees(id),
            ADD COLUMN released_at timestamptz,
            ADD COLUMN completed_by uuid REFERENCES core.employees(id),
            ADD COLUMN cancelled_at timestamptz,
            ADD COLUMN cancel_reason text;
        CREATE INDEX ix_production_orders_variant ON manufacturing.production_orders(output_variant_id);
        CREATE UNIQUE INDEX uq_production_orders_batch
            ON manufacturing.production_orders(output_batch_id) WHERE output_batch_id IS NOT NULL;
        CREATE INDEX ix_production_orders_created_by ON manufacturing.production_orders(created_by);
        CREATE INDEX ix_production_orders_released_by ON manufacturing.production_orders(released_by);
        CREATE INDEX ix_production_orders_completed_by ON manufacturing.production_orders(completed_by);
        CREATE INDEX ix_production_orders_status
            ON manufacturing.production_orders(status, created_at DESC);

        CREATE TABLE manufacturing.production_material_issues (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            production_order_id uuid NOT NULL
                REFERENCES manufacturing.production_orders(id) ON DELETE CASCADE,
            bom_item_id uuid NOT NULL REFERENCES manufacturing.bom_items(id),
            input_variant_id uuid NOT NULL REFERENCES products.product_variants(id),
            batch_id uuid REFERENCES inventory.batches(id),
            quantity numeric(18,4) NOT NULL CHECK (quantity > 0),
            movement_id uuid NOT NULL REFERENCES inventory.stock_movements(id),
            issued_by uuid REFERENCES core.employees(id),
            issued_at timestamptz NOT NULL DEFAULT now(),
            notes text
        );
        CREATE INDEX ix_material_issues_order
            ON manufacturing.production_material_issues(production_order_id);
        CREATE INDEX ix_material_issues_bom_item
            ON manufacturing.production_material_issues(bom_item_id);
        CREATE INDEX ix_material_issues_variant
            ON manufacturing.production_material_issues(input_variant_id);
        CREATE INDEX ix_material_issues_batch
            ON manufacturing.production_material_issues(batch_id);
        CREATE INDEX ix_material_issues_movement
            ON manufacturing.production_material_issues(movement_id);
        CREATE INDEX ix_material_issues_issued_by
            ON manufacturing.production_material_issues(issued_by);

        CREATE TABLE manufacturing.qc_tests (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            batch_id uuid NOT NULL REFERENCES inventory.batches(id),
            production_order_id uuid REFERENCES manufacturing.production_orders(id),
            parameter text NOT NULL,
            unit text,
            spec_min numeric(18,6),
            spec_max numeric(18,6),
            result_value numeric(18,6),
            result_text text,
            outcome text NOT NULL CHECK (outcome IN ('pass','fail')),
            tested_by uuid NOT NULL REFERENCES core.employees(id),
            tested_at timestamptz NOT NULL DEFAULT now(),
            note text,
            CONSTRAINT ck_qc_limits CHECK (spec_min IS NULL OR spec_max IS NULL OR spec_min <= spec_max),
            CONSTRAINT ck_qc_result CHECK (result_value IS NOT NULL OR result_text IS NOT NULL)
        );
        CREATE INDEX ix_qc_tests_batch ON manufacturing.qc_tests(batch_id, tested_at);
        CREATE INDEX ix_qc_tests_order ON manufacturing.qc_tests(production_order_id);
        CREATE INDEX ix_qc_tests_tested_by ON manufacturing.qc_tests(tested_by);
        """
    )
    for code, description in PERMISSIONS:
        bind.execute(
            sa.text(
                "INSERT INTO security.permissions (code, description) "
                "VALUES (:code, :description) ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "description": description},
        )
    for role, permissions in GRANTS.items():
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
    bind.execute(
        sa.text(
            "DELETE FROM security.role_permissions rp USING security.permissions p "
            "WHERE rp.permission_id = p.id AND p.code = ANY(:codes)"
        ),
        {"codes": list(_ALL)},
    )
    bind.execute(
        sa.text("DELETE FROM security.permissions WHERE code = ANY(:codes)"),
        {"codes": list(_ALL)},
    )
    op.execute(
        """
        DROP TABLE manufacturing.qc_tests;
        DROP TABLE manufacturing.production_material_issues;
        ALTER TABLE manufacturing.production_orders
            DROP COLUMN output_variant_id, DROP COLUMN output_batch_id, DROP COLUMN planned_end,
            DROP COLUMN notes, DROP COLUMN created_by, DROP COLUMN released_by,
            DROP COLUMN released_at, DROP COLUMN completed_by, DROP COLUMN cancelled_at,
            DROP COLUMN cancel_reason;
        ALTER TABLE manufacturing.bom_items
            DROP CONSTRAINT uq_bom_items_line, DROP COLUMN input_variant_id, DROP COLUMN line_no;
        ALTER TABLE manufacturing.boms
            DROP CONSTRAINT ck_boms_approval, DROP CONSTRAINT ck_boms_not_self_approved,
            DROP COLUMN output_variant_id, DROP COLUMN notes, DROP COLUMN created_by,
            DROP COLUMN approved_by, DROP COLUMN approved_at, DROP COLUMN retired_at,
            DROP COLUMN created_at;
        """
    )
