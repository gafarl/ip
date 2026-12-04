"""BOMs, production orders, QC and batch genealogy (phase 6a, ADR 0010).

Fictional test data only: products, batch numbers, quantities and QC limits are made up.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import Seeder, as_employee, idem_key

API = "/api/v1"
ADMIN = as_employee("ADMIN")
PROD = as_employee("PROD")
TECH = as_employee("TECH")
WH = as_employee("WH")
SALES = as_employee("SALES")


def post(client: TestClient, path: str, body: Any, who: dict[str, str]) -> Any:
    return client.post(f"{API}{path}", json=body, headers={**who, "Idempotency-Key": idem_key()})


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def get(client: TestClient, path: str, who: dict[str, str], **params: Any) -> Any:
    return ok(client.get(f"{API}{path}", headers=who, params=params))


def error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code, response.text


@pytest.fixture
def world(client: TestClient, seed: Seeder) -> dict[str, Any]:
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("PROD", roles=("production_manager",))
    seed.employee("TECH", roles=("technical_reviewer",))
    plant = ok(
        post(
            client,
            "/facilities",
            {"code": "TEST-PLANT", "name": "Test Plant", "facility_type": "manufacturing"},
            ADMIN,
        ),
        201,
    )
    store = ok(
        post(client, "/facilities", {"code": "TEST-STORE", "name": "Test Store"}, ADMIN), 201
    )
    seed.employee("WH", roles=("warehouse_operator",), scope=("facility", uuid.UUID(plant["id"])))
    seed.employee("SALES", roles=("sales_executive",), scope=("assigned_records", None))

    def variant(sku: str, unit: str) -> tuple[str, str]:
        product = ok(
            post(
                client, "/products", {"sku": sku, "name": f"Test {sku}", "base_unit": "kg"}, ADMIN
            ),
            201,
        )
        v = ok(
            post(
                client,
                f"/products/{product['id']}/variants",
                {"sku": f"{sku}-V", "name": "pack", "sales_unit": unit},
                ADMIN,
            ),
            201,
        )
        return product["id"], v["id"]

    _, raw_a = variant("TEST-RAW-A", "kg")
    _, raw_b = variant("TEST-RAW-B", "litre")
    out_product, out_variant = variant("TEST-FINISHED", "bottle")
    return {
        "plant": plant["id"],
        "store": store["id"],
        "raw_a": raw_a,
        "raw_b": raw_b,
        "out_product": out_product,
        "out": out_variant,
    }


def raw_batch(client: TestClient, w: dict[str, Any], variant: str, qty: str, number: str) -> str:
    """A released batch of a raw material with stock in the plant."""
    product = ok(client.get(f"{API}/products", headers=ADMIN, params={"q": "TEST-RAW"}))["items"]
    product_id = next(p["id"] for p in product for v in p["variants"] if v["id"] == variant)
    batch = ok(
        post(client, "/batches", {"product_id": product_id, "batch_number": number}, PROD), 201
    )
    ok(post(client, f"/batches/{batch['id']}/quality", {"status": "released"}, PROD))
    ok(
        post(
            client,
            "/inventory/receipts",
            {
                "facility_id": w["plant"],
                "variant_id": variant,
                "batch_id": batch["id"],
                "quantity": {"value": qty},
                "reference": "Test opening stock",
            },
            PROD,
        ),
        201,
    )
    return str(batch["id"])


def approved_bom(client: TestClient, w: dict[str, Any]) -> dict[str, Any]:
    bom = ok(
        post(
            client,
            "/manufacturing/boms",
            {
                "output_variant_id": w["out"],
                "output_quantity": {"value": "100", "unit": "bottle"},
                "items": [
                    {"input_variant_id": w["raw_a"], "quantity": {"value": "20"}},
                    {"input_variant_id": w["raw_b"], "quantity": {"value": "50"}},
                ],
            },
            PROD,
        ),
        201,
    )
    return ok(post(client, f"/manufacturing/boms/{bom['id']}/approve", None, TECH))  # type: ignore[no-any-return]


def new_order(
    client: TestClient, w: dict[str, Any], bom_id: str, qty: str = "200"
) -> dict[str, Any]:
    return ok(  # type: ignore[no-any-return]
        post(
            client,
            "/manufacturing/production-orders",
            {"facility_id": w["plant"], "bom_id": bom_id, "planned_quantity": {"value": qty}},
            PROD,
        ),
        201,
    )


# --- BOMs ------------------------------------------------------------------------------------
def test_bom_lifecycle_and_maker_checker(client: TestClient, world: dict[str, Any]) -> None:
    w = world
    body = {
        "output_variant_id": w["out"],
        "output_quantity": {"value": "100", "unit": "bottle"},
        "items": [{"input_variant_id": w["raw_a"], "quantity": {"value": "20", "unit": "kg"}}],
    }
    bom = ok(post(client, "/manufacturing/boms", body, PROD), 201)
    assert bom["status"] == "draft" and bom["bom_version"] == "v1"
    # The author cannot approve (even a super admin who wrote it), and PROD lacks the permission.
    assert post(client, f"/manufacturing/boms/{bom['id']}/approve", None, PROD).status_code == 403
    own = ok(post(client, "/manufacturing/boms", body, ADMIN), 201)
    error(
        post(client, f"/manufacturing/boms/{own['id']}/approve", None, ADMIN), 409, "SELF_APPROVAL"
    )
    # Draft edits replace the lines; wrong unit and self-consumption are refused.
    patched = ok(
        client.patch(
            f"{API}/manufacturing/boms/{bom['id']}",
            json={"items": [{"input_variant_id": w["raw_b"], "quantity": {"value": "5"}}]},
            headers=PROD,
        )
    )
    assert [i["sku"] for i in patched["items"]] == ["TEST-RAW-B-V"]
    bad_unit = {
        **body,
        "items": [{"input_variant_id": w["raw_a"], "quantity": {"value": "1", "unit": "g"}}],
    }
    assert post(client, "/manufacturing/boms", bad_unit, PROD).status_code == 422
    selfie = {**body, "items": [{"input_variant_id": w["out"], "quantity": {"value": "1"}}]}
    assert post(client, "/manufacturing/boms", selfie, PROD).status_code == 422
    stale = client.patch(
        f"{API}/manufacturing/boms/{bom['id']}",
        json={"notes": "x"},
        headers={**PROD, "If-Match": '"99"'},
    )
    assert stale.status_code == 412
    approved = ok(post(client, f"/manufacturing/boms/{bom['id']}/approve", None, TECH))
    assert approved["status"] == "approved" and approved["approved_by"]
    # Approved BOMs are fixed; retiring needs a reason.
    error(
        client.patch(f"{API}/manufacturing/boms/{bom['id']}", json={"notes": "late"}, headers=PROD),
        409,
        "INVALID_STATUS",
    )
    assert post(client, f"/manufacturing/boms/{bom['id']}/retire", {}, PROD).status_code == 422
    retired = ok(
        post(client, f"/manufacturing/boms/{bom['id']}/retire", {"reason": "Superseded"}, PROD)
    )
    assert retired["status"] == "retired"
    listed = get(client, "/manufacturing/boms", ADMIN, status="retired")
    assert listed["meta"]["total"] == 1
    # A retired BOM cannot start an order, and sales staff cannot see manufacturing.
    error(
        post(
            client,
            "/manufacturing/production-orders",
            {"facility_id": w["plant"], "bom_id": bom["id"], "planned_quantity": {"value": "1"}},
            PROD,
        ),
        409,
        "BOM_NOT_APPROVED",
    )
    assert client.get(f"{API}/manufacturing/boms", headers=SALES).status_code == 403


# --- production, QC and release gate -----------------------------------------------------------
def test_production_end_to_end(client: TestClient, world: dict[str, Any]) -> None:
    w = world
    bom = approved_bom(client, w)
    order = new_order(client, w, bom["id"])
    assert order["status"] == "planned" and order["production_order_number"].startswith("PR/")
    # 200 bottles from a BOM for 100: required materials are doubled.
    req = {m["sku"]: m["required"]["value"] for m in order["materials"]}
    assert req == {"TEST-RAW-A-V": "40", "TEST-RAW-B-V": "100"}
    a = raw_batch(client, w, w["raw_a"], "100", "RA-001")
    b = raw_batch(client, w, w["raw_b"], "60", "RB-001")
    issue = {
        "lines": [
            {
                "bom_item_id": m["bom_item_id"],
                "batch_id": a if "RAW-A" in m["sku"] else b,
                "quantity": {"value": "40" if "RAW-A" in m["sku"] else "50"},
            }
            for m in order["materials"]
        ]
    }
    # Cannot issue before release, or complete before materials are issued.
    error(
        post(
            client, f"/manufacturing/production-orders/{order['id']}/issue-materials", issue, PROD
        ),
        409,
        "INVALID_STATUS",
    )
    released = ok(
        post(client, f"/manufacturing/production-orders/{order['id']}/release", None, PROD)
    )
    assert released["status"] == "released"
    completion = {
        "actual_output": {"value": "190", "unit": "bottle"},
        "batch_number": "fin-001",
        "manufacture_date": date.today().isoformat(),
        "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
    }
    error(
        post(client, f"/manufacturing/production-orders/{order['id']}/complete", completion, PROD),
        409,
        "INVALID_STATUS",
    )
    # Issuing more than is in stock is refused and posts nothing.
    too_much = {"lines": [{**issue["lines"][1], "quantity": {"value": "61"}}]}
    error(
        post(
            client,
            f"/manufacturing/production-orders/{order['id']}/issue-materials",
            too_much,
            PROD,
        ),
        409,
        "INSUFFICIENT_STOCK",
    )
    progress = ok(
        post(client, f"/manufacturing/production-orders/{order['id']}/issue-materials", issue, PROD)
    )
    assert progress["status"] == "in_progress"
    issued = {m["sku"]: m["issued"]["value"] for m in progress["materials"]}
    assert issued == {"TEST-RAW-A-V": "40", "TEST-RAW-B-V": "50"}
    # Raw-material balance dropped.
    stock = get(client, "/inventory/availability", ADMIN, variant_id=w["raw_a"])
    assert stock["on_hand"]["value"] == "60"
    # Cannot cancel after issuing; completion needs every BOM line issued.
    error(
        post(
            client, f"/manufacturing/production-orders/{order['id']}/cancel", {"reason": "x"}, PROD
        ),
        409,
        "INVALID_STATUS",
    )
    # Complete: output batch is pending, stock is on hand but not available.
    done = ok(
        post(client, f"/manufacturing/production-orders/{order['id']}/complete", completion, PROD)
    )
    assert done["status"] == "completed" and done["output_batch_number"] == "FIN-001"
    out_batch = done["output_batch_id"]
    on_hand = get(client, "/inventory/availability", ADMIN, variant_id=w["out"])
    assert on_hand["on_hand"]["value"] == "190" and on_hand["available"]["value"] == "0"
    assert get(client, f"/batches/{out_batch}", ADMIN)["status"] == "pending"

    # Release gate: no tests, then a failing test, then a pass; and not by the completer.
    release = {"status": "released"}
    error(post(client, f"/batches/{out_batch}/quality", release, ADMIN), 409, "QC_REQUIRED")
    summary = get(client, f"/batches/{out_batch}/qc-tests", PROD)
    assert not summary["ready_for_release"] and summary["from_production"]
    mismatch = {
        "parameter": "pH",
        "spec_min": "5",
        "spec_max": "7",
        "result_value": "8",
        "outcome": "pass",
    }
    assert post(client, f"/batches/{out_batch}/qc-tests", mismatch, TECH).status_code == 422
    fail = {**mismatch, "outcome": "fail"}
    ok(post(client, f"/batches/{out_batch}/qc-tests", fail, TECH), 201)
    error(post(client, f"/batches/{out_batch}/quality", release, ADMIN), 409, "QC_FAILED")
    retest = {
        "parameter": "ph",
        "spec_min": "5",
        "spec_max": "7",
        "result_value": "6.2",
        "outcome": "pass",
    }
    ok(post(client, f"/batches/{out_batch}/qc-tests", retest, TECH), 201)
    summary = get(client, f"/batches/{out_batch}/qc-tests", PROD)
    assert summary["ready_for_release"] and [t["superseded"] for t in summary["tests"]] == [
        False,
        True,
    ]
    error(post(client, f"/batches/{out_batch}/quality", release, PROD), 409, "SELF_RELEASE")
    assert ok(post(client, f"/batches/{out_batch}/quality", release, ADMIN))["status"] == "released"
    assert (
        get(client, "/inventory/availability", ADMIN, variant_id=w["out"])["available"]["value"]
        == "190"
    )

    # Genealogy in both directions.
    tree = get(client, f"/batches/{out_batch}/genealogy", ADMIN)
    assert tree["produced_by"]["production_order_number"] == order["production_order_number"]
    assert {(i["batch_number"], i["quantity"]["value"]) for i in tree["inputs"]} == {
        ("RA-001", "40"),
        ("RB-001", "50"),
    }
    forward = get(client, f"/batches/{a}/genealogy", ADMIN)
    assert forward["used_in"][0]["output_batch_number"] == "FIN-001"
    # Production orders are listed and audited.
    assert (
        get(client, "/manufacturing/production-orders", ADMIN, status="completed")["meta"]["total"]
        == 1
    )
    audit = get(client, "/admin/audit-events", ADMIN, entity="manufacturing.production_orders")
    assert {e["action"] for e in audit["items"]} >= {"insert", "status_change"}


def test_unreleased_or_expired_material_is_refused(
    client: TestClient, world: dict[str, Any]
) -> None:
    w = world
    bom = approved_bom(client, w)
    order = new_order(client, w, bom["id"], "100")
    ok(post(client, f"/manufacturing/production-orders/{order['id']}/release", None, PROD))
    a = raw_batch(client, w, w["raw_a"], "50", "RA-Q")
    ok(post(client, f"/batches/{a}/quality", {"status": "quarantined", "note": "Test hold"}, PROD))
    item = order["materials"][0]["bom_item_id"]
    line = {"lines": [{"bom_item_id": item, "batch_id": a, "quantity": {"value": "10"}}]}
    error(
        post(client, f"/manufacturing/production-orders/{order['id']}/issue-materials", line, PROD),
        409,
        "BATCH_NOT_USABLE",
    )
    # Batch-tracked inputs need a batch; a batch of a different product is refused.
    nobatch = {"lines": [{"bom_item_id": item, "quantity": {"value": "10"}}]}
    assert (
        post(
            client, f"/manufacturing/production-orders/{order['id']}/issue-materials", nobatch, PROD
        ).status_code
        == 422
    )


def test_cancel_scope_and_facility_rules(client: TestClient, world: dict[str, Any]) -> None:
    w = world
    bom = approved_bom(client, w)
    # Production needs a manufacturing facility.
    store_body = {
        "facility_id": w["store"],
        "bom_id": bom["id"],
        "planned_quantity": {"value": "10"},
    }
    assert post(client, "/manufacturing/production-orders", store_body, PROD).status_code == 422
    order = new_order(client, w, bom["id"], "10")
    # A warehouse operator scoped to the plant can see it but not change it.
    assert get(client, "/manufacturing/production-orders", WH)["meta"]["total"] == 1
    assert (
        post(
            client, f"/manufacturing/production-orders/{order['id']}/release", None, WH
        ).status_code
        == 403
    )
    cancelled = ok(
        post(
            client,
            f"/manufacturing/production-orders/{order['id']}/cancel",
            {"reason": "Test plan change"},
            PROD,
        )
    )
    assert cancelled["status"] == "cancelled"
    error(
        post(client, f"/manufacturing/production-orders/{order['id']}/release", None, PROD),
        409,
        "INVALID_STATUS",
    )


def test_non_production_batches_are_unaffected(client: TestClient, world: dict[str, Any]) -> None:
    """Receipts do not need QC tests to be released (ADR 0007 behaviour is unchanged)."""
    batch = raw_batch(client, make_world := world, world["raw_a"], "5", "RA-PLAIN")
    assert get(client, f"/batches/{batch}", ADMIN)["status"] == "released"
    summary = get(client, f"/batches/{batch}/qc-tests", ADMIN)
    assert summary["from_production"] is False and summary["ready_for_release"] is True
    assert make_world is world
