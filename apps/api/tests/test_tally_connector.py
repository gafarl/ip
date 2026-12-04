"""End to end: the real connector package against the real API, with fictional fixture data."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi.testclient import TestClient
from test_inventory import ADMIN, get, ok, post
from test_tally import FIN, relay

from conftest import REPO_ROOT, Seeder
from gbo_tally_connector.client import ApiClient
from gbo_tally_connector.config import Config
from gbo_tally_connector.runner import run_once
from gbo_tally_connector.sources import FixtureSource

FIXTURES = REPO_ROOT / "connectors" / "tally-windows" / "tests" / "fixtures" / "sample"


def test_connector_round_trip(client: TestClient, seed: Seeder, engine: sa.Engine) -> None:
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("FIN", roles=("finance",))
    created = ok(post(client, "/tally/connectors", {"connector_name": "Fixture PC"}, ADMIN), 201)
    company = ok(
        post(
            client,
            "/tally/companies",
            {"connector_id": created["connector"]["id"], "tally_company_name": "Fixture Co"},
            ADMIN,
        ),
        201,
    )
    config = Config(
        api_base_url="http://localhost",
        connector_id=created["connector"]["id"],
        credential=created["credential"],
        source="fixture",
        fixture_dir=Path(FIXTURES),
    )
    api = ApiClient(config, client)
    source = FixtureSource(Path(FIXTURES), ["Fixture Co"])

    assert run_once(api, source) == "idle"
    assert get(client, "/tally/connectors", FIN)["items"][0]["health"] == "online"

    run: Any = ok(
        post(
            client, "/tally/sync-runs", {"tally_company_id": company["id"], "data_scope": []}, FIN
        ),
        202,
    )
    assert run_once(api, source) == "export_tally_data:succeeded"
    relay(engine)
    done = get(client, f"/tally/sync-runs/{run['id']}", FIN)
    assert done["status"] == "succeeded", done
    assert done["records_read"] == 10 and done["records_rejected"] == 0
    assert {r["status"] for r in done["reconciliation"]} == {"matched"}
    invoices = get(client, "/tally/invoices", FIN)
    assert invoices["meta"]["total"] == 2  # the cancelled one is hidden by default
    assert get(client, "/tally/invoices", FIN, include_cancelled=True)["meta"]["total"] == 3
    assert get(client, "/tally/outstanding", FIN)["total_pending"]["amount"] == "1300.00"

    test_run: Any = ok(
        post(
            client,
            "/tally/sync-runs",
            {"tally_company_id": company["id"], "sync_type": "test_connection", "data_scope": []},
            FIN,
        ),
        202,
    )
    assert run_once(api, source) == "test_connection:succeeded"
    assert get(client, f"/tally/sync-runs/{test_run['id']}", FIN)["status"] == "succeeded"
