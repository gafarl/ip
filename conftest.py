"""Shared test fixtures.

Database: if GBO_TEST_DATABASE_URL is set (CI uses a PostgreSQL 16 service), it is
used as the maintenance connection. Otherwise an embedded throwaway PostgreSQL is
started with `pgserver` (development machines without Docker).

A template database is migrated once per session; every test gets a fresh clone.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL, make_url

from gbo_api.config import Settings
from gbo_api.main import create_app

REPO_ROOT = Path(__file__).resolve().parent
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = url
    return config


@dataclass
class PgCluster:
    base: URL

    def url(self, database: str) -> str:
        return self.base.set(drivername="postgresql+psycopg", database=database).render_as_string(
            hide_password=False
        )

    def admin(self) -> psycopg.Connection[tuple[object, ...]]:
        dsn = self.base.set(drivername="postgresql").render_as_string(hide_password=False)
        return psycopg.connect(dsn, autocommit=True)

    def create_database(self, name: str, template: str | None = None) -> None:
        with self.admin() as conn:
            suffix = f" TEMPLATE {template}" if template else ""
            conn.execute(f'CREATE DATABASE "{name}"{suffix}')  # type: ignore[arg-type]

    def drop_database(self, name: str) -> None:
        with self.admin() as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def pg_cluster() -> Iterator[PgCluster]:
    configured = os.environ.get("GBO_TEST_DATABASE_URL")
    if configured:
        yield PgCluster(make_url(configured))
        return
    import logging

    import pgserver

    logging.getLogger("pgserver").setLevel(logging.WARNING)
    server = pgserver.get_server(tempfile.mkdtemp(prefix="gbo-test-pg-"), cleanup_mode="stop")
    yield PgCluster(make_url(server.get_uri()))
    server.cleanup()


@pytest.fixture(scope="session")
def template_db(pg_cluster: PgCluster) -> Iterator[str]:
    name = f"gbo_template_{uuid.uuid4().hex[:8]}"
    pg_cluster.create_database(name)
    command.upgrade(alembic_config(pg_cluster.url(name)), "head")
    yield name
    pg_cluster.drop_database(name)


@pytest.fixture
def fresh_db_name(pg_cluster: PgCluster) -> Iterator[str]:
    """An empty database (no migrations) for migration tests."""
    name = f"gbo_empty_{uuid.uuid4().hex[:8]}"
    pg_cluster.create_database(name)
    yield name
    pg_cluster.drop_database(name)


@pytest.fixture
def database_url(pg_cluster: PgCluster, template_db: str) -> Iterator[str]:
    name = f"gbo_test_{uuid.uuid4().hex[:8]}"
    pg_cluster.create_database(name, template=template_db)
    yield pg_cluster.url(name)
    pg_cluster.drop_database(name)


@pytest.fixture
def engine(database_url: str) -> Iterator[sa.Engine]:
    eng = sa.create_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        env="test",
        auth_mode="dev",
        database_url=database_url,
        log_json=False,
        file_storage_dir=tmp_path / "files",
    )


@pytest.fixture
def app(settings: Settings) -> Iterator[FastAPI]:
    application = create_app(settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


class Seeder:
    """Direct-SQL helpers to arrange test data (bypasses the API on purpose)."""

    def __init__(self, engine: sa.Engine) -> None:
        self.engine = engine

    def employee(
        self,
        code: str,
        *,
        roles: tuple[str, ...] = (),
        status: str = "active",
        idp: tuple[str, str] | None = None,
        scope: tuple[str, uuid.UUID | None] = ("company", None),
    ) -> uuid.UUID:
        with self.engine.begin() as conn:
            employee_id: uuid.UUID = conn.execute(
                sa.text(
                    "INSERT INTO core.employees (employee_code, full_name, employment_status, "
                    "idp_issuer, idp_subject) VALUES (:code, :name, :status, :iss, :sub) RETURNING id"
                ),
                {
                    "code": code,
                    "name": f"Test {code}",
                    "status": status,
                    "iss": idp[0] if idp else None,
                    "sub": idp[1] if idp else None,
                },
            ).scalar_one()
            for role in roles:
                conn.execute(
                    sa.text(
                        "INSERT INTO security.employee_roles (employee_id, role_id, scope_type, scope_id) "
                        "SELECT :eid, id, :st, :sid FROM security.roles WHERE code = :role"
                    ),
                    {"eid": employee_id, "role": role, "st": scope[0], "sid": scope[1]},
                )
        return employee_id

    def territory(
        self, name: str = "Test State", *, parent: uuid.UUID | None = None, kind: str = "state"
    ) -> uuid.UUID:
        with self.engine.begin() as conn:
            return conn.execute(  # type: ignore[no-any-return]
                sa.text(
                    "INSERT INTO core.territories (name, territory_type, parent_id) "
                    "VALUES (:n, :k, :p) RETURNING id"
                ),
                {"n": name, "k": kind, "p": parent},
            ).scalar_one()

    def scalar(self, sql: str, **params: object) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(sa.text(sql), params).scalar()

    def audit_rows(self, **filters: object) -> list[sa.Row[tuple[object, ...]]]:
        clauses = " AND ".join(f"{k} = :{k}" for k in filters) or "true"
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(f"SELECT * FROM security.audit_log WHERE {clauses} ORDER BY id"),  # noqa: S608
                    filters,
                ).all()
            )


@pytest.fixture
def seed(engine: sa.Engine) -> Seeder:
    return Seeder(engine)


def as_employee(code: str) -> dict[str, str]:
    return {"X-Dev-Employee-Code": code}


def idem_key() -> str:
    return f"test-{uuid.uuid4().hex}"
