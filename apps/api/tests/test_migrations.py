"""Release gate 1: migrations apply to an empty database and upgrade from a prior version."""

import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.exc import DBAPIError, IntegrityError

from conftest import PgCluster, alembic_config

FK_WITHOUT_INDEX = """
SELECT c.conrelid::regclass::text AS tbl, a.attname AS col
FROM pg_constraint c
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
  AND NOT EXISTS (
      SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
"""


def test_upgrade_downgrade_upgrade_on_empty_database(
    pg_cluster: PgCluster, fresh_db_name: str
) -> None:
    url = pg_cluster.url(fresh_db_name)
    config = alembic_config(url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "0001")  # prior version
    command.upgrade(config, "head")  # upgrade path from the baseline
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == "0010"
        tables = conn.execute(
            sa.text(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN "
                "('pg_catalog','information_schema','public')"
            )
        ).scalar()
        # 64 baseline + idempotency_keys + outbox_messages + document_sequences
        # + lead_duplicate_matches + quotation_revisions + approval_requests + approval_policy
        assert tables == 84
    engine.dispose()


def test_every_foreign_key_is_indexed(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        missing = conn.execute(sa.text(FK_WITHOUT_INDEX)).all()
    assert missing == []


def test_audit_log_is_append_only(engine: sa.Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO security.audit_log (schema_name, table_name, action) "
                "VALUES ('core','employees','insert')"
            )
        )
    for statement in (
        "UPDATE security.audit_log SET reason = 'tampered'",
        "DELETE FROM security.audit_log",
        "TRUNCATE security.audit_log",
    ):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
            conn.execute(sa.text(statement))


def test_stock_ledger_is_append_only(engine: sa.Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO inventory.facilities (facility_code, facility_name, facility_type) "
            "VALUES ('TEST-WH', 'Test warehouse', 'warehouse');"
            "INSERT INTO products.products (sku, product_name, base_uom) "
            "VALUES ('TEST-SKU', 'Test product', 'kg');"
            "INSERT INTO inventory.stock_movements (facility_id, product_id, movement_type, quantity, direction) "
            "SELECT f.id, p.id, 'receipt', 10, 'in' FROM inventory.facilities f, products.products p;"
        )
    for statement in (
        "UPDATE inventory.stock_movements SET quantity = 999",
        "DELETE FROM inventory.stock_movements",
    ):
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
            conn.execute(sa.text(statement))


def test_role_scope_requires_matching_scope_id(engine: sa.Engine) -> None:
    with engine.begin() as conn:
        employee_id = conn.execute(
            sa.text("INSERT INTO core.employees (full_name) VALUES ('x') RETURNING id")
        ).scalar_one()
    bad_grants = [("territory", None), ("company", uuid.uuid4())]
    for scope_type, scope_id in bad_grants:
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO security.employee_roles (employee_id, role_id, scope_type, scope_id) "
                    "SELECT :e, id, :st, :sid FROM security.roles WHERE code = 'auditor'"
                ),
                {"e": employee_id, "st": scope_type, "sid": scope_id},
            )


def test_duplicate_company_grant_rejected(engine: sa.Engine) -> None:
    insert = sa.text(
        "INSERT INTO security.employee_roles (employee_id, role_id, scope_type) "
        "SELECT :e, id, 'company' FROM security.roles WHERE code = 'auditor'"
    )
    with engine.begin() as conn:
        employee_id = conn.execute(
            sa.text("INSERT INTO core.employees (full_name) VALUES ('x') RETURNING id")
        ).scalar_one()
        conn.execute(insert, {"e": employee_id})
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert, {"e": employee_id})


def test_updated_at_is_maintained_by_trigger(engine: sa.Engine) -> None:
    with engine.begin() as conn:
        org_id, created = conn.execute(
            sa.text(
                "INSERT INTO core.organisations (legal_name, organisation_type) "
                "VALUES ('A', 'dealer') RETURNING id, updated_at"
            )
        ).one()
    with engine.begin() as conn:
        updated = conn.execute(
            sa.text(
                "UPDATE core.organisations SET display_name = 'B' WHERE id = :id RETURNING updated_at"
            ),
            {"id": org_id},
        ).scalar_one()
    assert updated > created


def test_bom_keeps_its_own_version_column(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        columns = set(
            conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'manufacturing' AND table_name = 'boms'"
                )
            ).scalars()
        )
    assert {"version", "row_version", "updated_at"} <= columns


def test_reference_roles_seeded(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        roles = set(conn.execute(sa.text("SELECT code FROM security.roles")).scalars())
        employees = conn.execute(sa.text("SELECT count(*) FROM core.employees")).scalar()
    assert len(roles) == 12 and "export_manager" in roles
    assert employees == 0  # migrations never create people
