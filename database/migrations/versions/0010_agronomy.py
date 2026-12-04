"""Agronomy slice (phase 6b): farms, farmer cases and reviewed recommendations.

Provisional rules (docs/decisions/0011-agronomy-review-provisional-rules.md, spec-review D14):
  * Every recommendation starts `pending_review`; there is no `not_required`.
  * Author and reviewer are server-derived and must differ (also a database check).
  * Crop-specific facts live in a jsonb `attributes`, not in mango-only columns.
  * No agronomy content (doses, products, claims) is seeded; GBO's people enter it.

Changes:
 1. agronomy.farms: crop context, location text, attributes, author. (row_version/updated_at
    and the touch trigger already exist from 0002.)
 2. agronomy.farmer_cases: symptoms, attributes, author. (row_version/updated_at from 0002.)
 3. agronomy.case_recommendations: items, safety notes, sources, ai_generated, review fields,
    outcome fields, plus row_version/updated_at/touch trigger (not covered by 0002).
 4. Agronomy permissions with draft grants (`agronomy.view` already exists from 0003).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: tuple[tuple[str, str], ...] = (
    ("agronomy.read", "View farms, farmer cases and recommendations"),
    ("agronomy.farms.manage", "Register and edit farms (company-wide only)"),
    ("agronomy.cases.manage", "Open and edit farmer cases; record follow-up and outcomes"),
    ("agronomy.recommendations.write", "Write and edit pending recommendations"),
    (
        "agronomy.recommendations.review",
        "Approve or reject recommendations written by someone else",
    ),
)
_ALL = tuple(code for code, _ in PERMISSIONS)
_READ = ("agronomy.read",)
# DRAFT grants, documented in docs/role-permission-matrix.md.
GRANTS: dict[str, tuple[str, ...]] = {
    "super_admin": _ALL,
    "executive": _READ,
    "auditor": _READ,
    "agronomist": (
        *_READ,
        "agronomy.farms.manage",
        "agronomy.cases.manage",
        "agronomy.recommendations.write",
    ),
    "technical_reviewer": (*_READ, "agronomy.recommendations.review"),
}


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(
        """
        ALTER TABLE agronomy.farms
            ADD COLUMN primary_crop text,
            ADD COLUMN variety text,
            ADD COLUMN irrigation_source text,
            ADD COLUMN location_text text,
            ADD COLUMN attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD CONSTRAINT ck_farms_attributes CHECK (jsonb_typeof(attributes) = 'object'),
            ADD CONSTRAINT ck_farms_coordinates CHECK (
                (latitude IS NULL OR latitude BETWEEN -90 AND 90)
                AND (longitude IS NULL OR longitude BETWEEN -180 AND 180)
            );
        CREATE INDEX ix_farms_created_by ON agronomy.farms(created_by);

        ALTER TABLE agronomy.farmer_cases
            ADD COLUMN symptoms text[] NOT NULL DEFAULT '{}',
            ADD COLUMN attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD CONSTRAINT ck_cases_attributes CHECK (jsonb_typeof(attributes) = 'object');
        CREATE INDEX ix_farmer_cases_created_by ON agronomy.farmer_cases(created_by);
        CREATE INDEX ix_farmer_cases_status ON agronomy.farmer_cases(status, opened_at DESC);

        ALTER TABLE agronomy.case_recommendations
            ADD COLUMN items jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN safety_notes text,
            ADD COLUMN source_references text[] NOT NULL DEFAULT '{}',
            ADD COLUMN ai_generated boolean NOT NULL DEFAULT false,
            ADD COLUMN review_status text NOT NULL DEFAULT 'pending_review'
                CHECK (review_status IN ('pending_review','approved','rejected')),
            ADD COLUMN reviewed_by uuid REFERENCES core.employees(id),
            ADD COLUMN reviewed_at timestamptz,
            ADD COLUMN review_note text,
            ADD COLUMN outcome text
                CHECK (outcome IN ('effective','partly_effective','not_effective','unknown')),
            ADD COLUMN outcome_recorded_by uuid REFERENCES core.employees(id),
            ADD COLUMN outcome_recorded_at timestamptz,
            ADD COLUMN row_version integer NOT NULL DEFAULT 1,
            ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_reco_items CHECK (jsonb_typeof(items) = 'array'),
            ADD CONSTRAINT ck_reco_review_complete CHECK (
                (review_status = 'pending_review') = (reviewed_at IS NULL AND reviewed_by IS NULL)
            ),
            ADD CONSTRAINT ck_reco_not_self_reviewed
                CHECK (reviewed_by IS NULL OR reviewed_by IS DISTINCT FROM recommended_by),
            ADD CONSTRAINT ck_reco_rejection_reason
                CHECK (review_status <> 'rejected' OR review_note IS NOT NULL),
            ADD CONSTRAINT ck_reco_outcome_after_approval
                CHECK (outcome IS NULL OR review_status = 'approved');
        CREATE TRIGGER trg_case_recommendations_touch_updated_at
            BEFORE UPDATE ON agronomy.case_recommendations
            FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
        CREATE INDEX ix_reco_reviewed_by ON agronomy.case_recommendations(reviewed_by);
        CREATE INDEX ix_reco_outcome_by ON agronomy.case_recommendations(outcome_recorded_by);
        CREATE INDEX ix_reco_review_status
            ON agronomy.case_recommendations(review_status, recommended_at);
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
        DROP TRIGGER trg_case_recommendations_touch_updated_at ON agronomy.case_recommendations;
        ALTER TABLE agronomy.case_recommendations
            DROP CONSTRAINT ck_reco_outcome_after_approval, DROP CONSTRAINT ck_reco_rejection_reason,
            DROP CONSTRAINT ck_reco_not_self_reviewed, DROP CONSTRAINT ck_reco_review_complete,
            DROP CONSTRAINT ck_reco_items,
            DROP COLUMN items, DROP COLUMN safety_notes, DROP COLUMN source_references,
            DROP COLUMN ai_generated, DROP COLUMN review_status, DROP COLUMN reviewed_by,
            DROP COLUMN reviewed_at, DROP COLUMN review_note, DROP COLUMN outcome,
            DROP COLUMN outcome_recorded_by, DROP COLUMN outcome_recorded_at,
            DROP COLUMN row_version, DROP COLUMN updated_at;
        ALTER TABLE agronomy.farmer_cases
            DROP CONSTRAINT ck_cases_attributes, DROP COLUMN symptoms, DROP COLUMN attributes,
            DROP COLUMN created_by;
        DROP INDEX agronomy.ix_farmer_cases_status;
        ALTER TABLE agronomy.farms
            DROP CONSTRAINT ck_farms_coordinates, DROP CONSTRAINT ck_farms_attributes,
            DROP COLUMN primary_crop, DROP COLUMN variety, DROP COLUMN irrigation_source,
            DROP COLUMN location_text, DROP COLUMN attributes, DROP COLUMN created_by;
        """
    )
