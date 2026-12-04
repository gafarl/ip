"""Command centre dashboards and CSV reports (phase 7, ADR 0012).

Fictional placeholder data only.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from conftest import Seeder, as_employee, idem_key

API = "/api/v1"
ADMIN = as_employee("ADMIN")
EXEC = as_employee("EXEC")
SALESMGR = as_employee("SALESMGR")
SALES = as_employee("SALES")
AUDIT = as_employee("AUDIT")
AGRO = as_employee("AGRO")
TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).date()


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response


@pytest.fixture
def world(client: TestClient, seed: Seeder) -> dict[str, Any]:
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("EXEC", roles=("executive",))
    seed.employee("SALESMGR", roles=("sales_manager",))
    seed.employee("SALES", roles=("sales_executive",), scope=("assigned_records", None))
    seed.employee("AUDIT", roles=("auditor",))
    seed.employee("AGRO", roles=("agronomist",))
    org = ok(
        client.post(
            f"{API}/organisations",
            json={"name": "=Test Orchard Ltd", "organisation_type": "farmer"},
            headers={**ADMIN, "Idempotency-Key": idem_key()},
        ),
        201,
    ).json()
    return {"org": org["id"]}


def add_order(seed: Seeder, org: str, status: str, total: str, when: Any = TODAY) -> None:
    with seed.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO sales.sales_orders (order_number, organisation_id, order_date, status, "
                "subtotal, tax_total, grand_total) VALUES (:n, :o, :d, :s, :t, 0, :t)"
            ),
            {"n": f"TEST/{uuid.uuid4().hex[:8]}", "o": org, "d": when, "s": status, "t": total},
        )


def section(data: dict[str, Any], key: str) -> dict[str, Any]:
    found = [s for s in data["sections"] if s["key"] == key]
    assert len(found) == 1, [s["key"] for s in data["sections"]]
    return found[0]


def kpi(sec: dict[str, Any], key: str) -> str:
    return next(k["value"] for k in sec["kpis"] if k["key"] == key)


def test_dashboard_sales_figures_and_labels(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    add_order(seed, world["org"], "confirmed", "1000.50")
    add_order(seed, world["org"], "fulfilled", "200.00")
    add_order(seed, world["org"], "draft", "999.00")
    add_order(seed, world["org"], "cancelled", "999.00")
    add_order(seed, world["org"], "pending_approval", "50.00")
    add_order(seed, world["org"], "confirmed", "7777.00", TODAY - timedelta(days=90))
    data = ok(client.get(f"{API}/intelligence/dashboard", headers=EXEC)).json()
    sales = section(data, "sales")
    assert kpi(sales, "orders") == "3"  # confirmed, fulfilled, pending_approval in period
    assert kpi(sales, "order_value_inr") == "1,250.50"
    assert kpi(sales, "awaiting_approval") == "1"
    statuses = {r["label"]: r["count"] for r in sales["breakdowns"][0]["rows"]}
    assert statuses["draft"] == 1 and statuses["confirmed"] == 1
    # Every section names its definitions, source, scope and as-of time (build prompt K).
    for sec in data["sections"]:
        assert sec["source"] and sec["scope"] and sec["as_of"]
        assert all(k["definition"] for k in sec["kpis"])
    assert data["omitted_sections"] == []
    assert any("Tally" in note for note in data["not_included"])
    # A wider period includes the old order.
    wide = ok(
        client.get(
            f"{API}/intelligence/dashboard",
            headers=EXEC,
            params={"from_date": (TODAY - timedelta(days=120)).isoformat()},
        )
    ).json()
    assert kpi(section(wide, "sales"), "order_value_inr") == "9,027.50"


def test_dashboard_sections_follow_role(client: TestClient, world: dict[str, Any]) -> None:
    mgr = ok(client.get(f"{API}/intelligence/dashboard", headers=SALESMGR)).json()
    assert {s["key"] for s in mgr["sections"]} == {"sales", "stock", "dispatch"}
    assert set(mgr["omitted_sections"]) == {"Production and QC", "Agronomy review queue"}
    full = ok(client.get(f"{API}/intelligence/dashboard", headers=AUDIT)).json()
    assert len(full["sections"]) == 5
    # No command_centre.view: refused. Agronomist has none either.
    assert client.get(f"{API}/intelligence/dashboard", headers=SALES).status_code == 403
    assert client.get(f"{API}/intelligence/dashboard", headers=AGRO).status_code == 403
    assert client.get(f"{API}/intelligence/dashboard").status_code == 401


def test_narrow_scope_gets_no_aggregate(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    """A manager whose sales grant is limited to a territory must not see company totals."""
    territory = seed.territory("Test Zone")
    seed.employee("SCOPED", roles=("sales_manager",), scope=("territory", territory))
    data = ok(client.get(f"{API}/intelligence/dashboard", headers=as_employee("SCOPED"))).json()
    assert data["sections"] == [] or all(s["key"] not in {"sales"} for s in data["sections"])
    assert "Sales" in data["omitted_sections"]


def test_other_sections_render_with_no_data(client: TestClient, world: dict[str, Any]) -> None:
    data = ok(client.get(f"{API}/intelligence/dashboard", headers=ADMIN)).json()
    assert kpi(section(data, "dispatch"), "open_claims") == "0"
    assert kpi(section(data, "production"), "completed") == "0"
    assert kpi(section(data, "stock"), "variants_with_stock") == "0"
    assert kpi(section(data, "agronomy"), "pending_review") == "0"
    assert kpi(section(data, "agronomy"), "oldest_pending") == "none waiting"


def test_agronomy_counts_hold_no_farmer_details(client: TestClient, world: dict[str, Any]) -> None:
    case = ok(
        client.post(
            f"{API}/agronomy/cases",
            json={
                "organisation_id": world["org"],
                "crop": "TestCrop",
                "problem_summary": "Placeholder problem",
            },
            headers={**AGRO, "Idempotency-Key": idem_key()},
        ),
        201,
    ).json()
    ok(
        client.post(
            f"{API}/agronomy/cases/{case['id']}/recommendations",
            json={"recommendation_text": "PLACEHOLDER advice text for testing only"},
            headers={**AGRO, "Idempotency-Key": idem_key()},
        ),
        201,
    )
    data = ok(client.get(f"{API}/intelligence/dashboard", headers=EXEC)).json()
    assert kpi(section(data, "agronomy"), "pending_review") == "1"
    assert "PLACEHOLDER" not in str(data) and "Orchard" not in str(data)
    csv_text = ok(client.get(f"{API}/reports/agronomy-review/export.csv", headers=EXEC)).text
    assert case["case_number"] in csv_text and "TestCrop" in csv_text
    assert "PLACEHOLDER" not in csv_text and "Orchard" not in csv_text


def test_bad_period_is_refused(client: TestClient, world: dict[str, Any]) -> None:
    r = client.get(
        f"{API}/intelligence/dashboard",
        headers=EXEC,
        params={"from_date": "2026-05-02", "to_date": "2026-05-01"},
    )
    assert r.status_code == 422


def test_csv_export_content_safety_and_audit(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    add_order(seed, world["org"], "confirmed", "10.00")
    response = ok(client.get(f"{API}/reports/sales-orders/export.csv", headers=EXEC))
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["x-export-rows"] == "1"
    assert response.headers["x-export-truncated"] == "false"
    body = response.content
    assert body.startswith(b"\xef\xbb\xbf")
    text = body.decode("utf-8-sig")
    lines = text.strip().split("\r\n")
    assert lines[0].startswith("report,Sales orders,as_of,")
    assert lines[1] == "order_number,order_date,status,customer,currency,grand_total"
    # The customer name starts with "=": it must not reach a spreadsheet as a formula.
    assert "'=Test Orchard Ltd" in lines[2]
    assert ",=Test" not in lines[2]
    events = seed.audit_rows(schema_name="reports", table_name="exports", action="access")
    assert len(events) == 1
    new = events[0].new_values
    assert new["report"] == "sales-orders" and new["rows"] == 1 and new["truncated"] is False


def test_csv_export_access(client: TestClient, world: dict[str, Any], seed: Seeder) -> None:
    # sales_manager has reports.view and sales.view: may export sales, not production.
    assert client.get(f"{API}/reports/sales-orders/export.csv", headers=SALESMGR).status_code == 200
    assert client.get(f"{API}/reports/production/export.csv", headers=SALESMGR).status_code == 403
    # sales_executive has neither command centre nor reports.
    assert client.get(f"{API}/reports/sales-orders/export.csv", headers=SALES).status_code == 403
    assert client.get(f"{API}/reports/nope/export.csv", headers=ADMIN).status_code == 404
    # Refused and unknown requests leave no export audit entry; only the allowed one does.
    assert len(seed.audit_rows(schema_name="reports", table_name="exports")) == 1


def test_report_list_follows_access(client: TestClient, world: dict[str, Any]) -> None:
    mgr = ok(client.get(f"{API}/reports", headers=SALESMGR)).json()
    assert {r["key"] for r in mgr} == {
        "sales-orders",
        "stock",
        "expiring-batches",
        "claims",
        "logistics-issues",
    }
    assert len(ok(client.get(f"{API}/reports", headers=ADMIN)).json()) == 8
    assert client.get(f"{API}/reports", headers=SALES).status_code == 403


def test_other_exports_run_empty(client: TestClient, world: dict[str, Any]) -> None:
    for report in (
        "stock",
        "claims",
        "production",
        "expiring-batches",
        "logistics-issues",
        "qc-tests",
    ):
        r = ok(client.get(f"{API}/reports/{report}/export.csv", headers=ADMIN))
        assert r.headers["x-export-rows"] == "0", report


def test_expiring_batches_and_qc_exports(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    with seed.engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO inventory.facilities (facility_code, facility_name, facility_type) "
            "VALUES ('TEST-WH', 'Test warehouse', 'warehouse');"
            "INSERT INTO products.products (sku, product_name, base_uom) "
            "VALUES ('TEST-SKU', 'Test product', 'kg');"
            "INSERT INTO products.product_variants (product_id, sku, variant_name) "
            "SELECT id, 'TEST-SKU-1', 'Test pack' FROM products.products;"
        )
        for number, days in (("TEST-SOON", 30), ("TEST-LATER", 400), ("TEST-EMPTY", 10)):
            conn.execute(
                sa.text(
                    "INSERT INTO inventory.batches (product_id, batch_number, expiry_date) "
                    "SELECT id, :n, CURRENT_DATE + :d FROM products.products"
                ),
                {"n": number, "d": days},
            )
        for number, qty in (("TEST-SOON", 5), ("TEST-LATER", 5), ("TEST-EMPTY", 0)):
            if qty:
                conn.execute(
                    sa.text(
                        "INSERT INTO inventory.stock_movements (facility_id, product_id, "
                        "product_variant_id, batch_id, movement_type, quantity, direction) "
                        "SELECT f.id, v.product_id, v.id, b.id, 'receipt', :q, 'in' "
                        "FROM inventory.facilities f, products.product_variants v, "
                        "inventory.batches b WHERE b.batch_number = :n"
                    ),
                    {"q": qty, "n": number},
                )
        conn.execute(
            sa.text(
                "INSERT INTO manufacturing.qc_tests (batch_id, parameter, result_text, outcome, tested_by) "
                "SELECT b.id, '=pH', 'low', 'fail', e.id FROM inventory.batches b, core.employees e "
                "WHERE b.batch_number = 'TEST-SOON' LIMIT 1"
            )
        )
    text = ok(client.get(f"{API}/reports/expiring-batches/export.csv", headers=EXEC)).text
    assert "TEST-SOON" in text
    assert "TEST-LATER" not in text and "TEST-EMPTY" not in text
    qc = ok(client.get(f"{API}/reports/qc-tests/export.csv", headers=EXEC))
    assert qc.headers["x-export-rows"] == "1"
    assert "TEST-SOON,'=pH" in qc.text  # a formula-looking parameter is neutralised
    # Sales managers hold no manufacturing access: the QC export is refused.
    assert client.get(f"{API}/reports/qc-tests/export.csv", headers=SALESMGR).status_code == 403
    assert len(seed.audit_rows(schema_name="reports", table_name="exports")) == 2
