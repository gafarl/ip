"""Facilities, batches, the stock ledger, adjustments and dispatches (phase 4a, ADR 0007).

Fictional test data only: facility names, batch numbers, prices and quantities are made up.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from test_contract import SPEC_PATH, validator

from conftest import Seeder, as_employee, idem_key

API = "/api/v1"
ADMIN = as_employee("ADMIN")
MGR = as_employee("MGR")
WH = as_employee("WH")
WH2 = as_employee("WH2")
PROD = as_employee("PROD")
FIN = as_employee("FIN")
LOG = as_employee("LOG")
SALES = as_employee("SALES")


def post(client: TestClient, path: str, body: Any, who: dict[str, str]) -> Any:
    return client.post(f"{API}{path}", json=body, headers={**who, "Idempotency-Key": idem_key()})


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def get(client: TestClient, path: str, who: dict[str, str], **params: Any) -> Any:
    return ok(client.get(f"{API}{path}", headers=who, params=params))


@pytest.fixture
def world(client: TestClient, seed: Seeder) -> dict[str, Any]:
    """Two facilities, a batch-tracked and an untracked product, and the people who use them."""
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("MGR", roles=("sales_manager",))
    seed.employee("PROD", roles=("production_manager",))
    seed.employee("FIN", roles=("finance",))
    seed.employee("LOG", roles=("dispatch_logistics",))
    seed.employee("SALES", roles=("sales_executive",), scope=("assigned_records", None))
    main = ok(
        post(client, "/facilities", {"code": "test-wh1", "name": "Test Warehouse One"}, ADMIN), 201
    )
    other = ok(
        post(client, "/facilities", {"code": "TEST-WH2", "name": "Test Warehouse Two"}, ADMIN), 201
    )
    seed.employee("WH", roles=("warehouse_operator",), scope=("facility", uuid.UUID(main["id"])))
    seed.employee("WH2", roles=("warehouse_operator",), scope=("facility", uuid.UUID(other["id"])))

    tracked = ok(
        post(
            client,
            "/products",
            {"sku": "TEST-BIO", "name": "Test Bio Liquid", "base_unit": "litre", "gst_rate": "5"},
            ADMIN,
        ),
        201,
    )
    bottle = ok(
        post(
            client,
            f"/products/{tracked['id']}/variants",
            {
                "sku": "TEST-BIO-1L",
                "name": "1 litre",
                "pack_size": "1",
                "pack_uom": "litre",
                "sales_unit": "bottle",
            },
            ADMIN,
        ),
        201,
    )
    plain = ok(
        post(
            client,
            "/products",
            {"sku": "TEST-MIX", "name": "Test Mix", "base_unit": "kg", "batch_tracked": False},
            ADMIN,
        ),
        201,
    )
    bag = ok(
        post(
            client,
            f"/products/{plain['id']}/variants",
            {
                "sku": "TEST-MIX-25",
                "name": "25 kg bag",
                "pack_size": "25",
                "pack_uom": "kg",
                "sales_unit": "bag",
            },
            ADMIN,
        ),
        201,
    )
    return {
        "main": main["id"],
        "other": other["id"],
        "product": tracked["id"],
        "bottle": bottle["id"],
        "plain": plain["id"],
        "bag": bag["id"],
    }


def make_batch(
    client: TestClient, w: dict[str, Any], number: str, *, release: bool = True, **extra: Any
) -> str:
    batch = ok(
        post(
            client, "/batches", {"product_id": w["product"], "batch_number": number, **extra}, PROD
        ),
        201,
    )
    assert batch["status"] == "pending"
    if release:
        batch = ok(post(client, f"/batches/{batch['id']}/quality", {"status": "released"}, PROD))
        assert batch["status"] == "released"
    return str(batch["id"])


def receive(
    client: TestClient,
    facility: str,
    variant: str,
    qty: str,
    batch: str | None = None,
    who: dict[str, str] = WH,
) -> Any:
    body = {
        "facility_id": facility,
        "variant_id": variant,
        "quantity": {"value": qty},
        "reference": "Opening stock (test)",
    }
    if batch:
        body["batch_id"] = batch
    return post(client, "/inventory/receipts", body, who)


def availability(client: TestClient, variant: str, **params: Any) -> Any:
    return get(client, "/inventory/availability", ADMIN, variant_id=variant, **params)


def confirmed_order(client: TestClient, lines: list[tuple[str, str]]) -> dict[str, Any]:
    customer = ok(
        post(
            client,
            "/organisations",
            {"name": f"Test Agro {uuid.uuid4().hex[:6]}", "organisation_type": "dealer"},
            MGR,
        ),
        201,
    )
    body = {
        "organisation_id": customer["id"],
        "items": [
            {"variant_id": v, "quantity": {"value": q}, "unit_price": {"amount": "100"}}
            for v, q in lines
        ],
    }
    order = ok(post(client, "/sales-orders", body, MGR), 201)
    order = ok(post(client, f"/sales-orders/{order['id']}/confirm", None, MGR))
    if order["status"] == "pending_approval":
        seed_mgr2 = as_employee("ADMIN")
        req = get(client, "/approval-requests", seed_mgr2, document_type="sales_order")["items"][0]
        ok(
            post(
                client, f"/approval-requests/{req['id']}/decide", {"decision": "approve"}, seed_mgr2
            )
        )
        order = get(client, f"/sales-orders/{order['id']}", MGR)
    assert order["status"] == "confirmed", order
    return order  # type: ignore[no-any-return]


# --- facilities and batches --------------------------------------------------------------------
def test_facilities_and_scope(client: TestClient, world: dict[str, Any]) -> None:
    codes = [f["code"] for f in get(client, "/facilities", ADMIN)["items"]]
    assert codes == ["TEST-WH1", "TEST-WH2"]
    assert [f["code"] for f in get(client, "/facilities", WH)["items"]] == ["TEST-WH1"]
    dup = post(client, "/facilities", {"code": "TEST-WH1", "name": "Again"}, ADMIN)
    assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE_FACILITY"
    assert post(client, "/facilities", {"code": "X", "name": "No"}, WH).status_code == 403
    # A facility-scoped operator cannot receive into another facility.
    response = receive(client, world["other"], world["bag"], "5")
    assert response.status_code == 422
    ok(receive(client, world["other"], world["bag"], "5", who=WH2), 201)


def test_batches_need_quality_release(client: TestClient, world: dict[str, Any]) -> None:
    pending = make_batch(client, world, "tb-001", release=False)
    ok(receive(client, world["main"], world["bottle"], "10", pending), 201)
    stock = availability(client, world["bottle"])
    assert (stock["on_hand"]["value"], stock["available"]["value"]) == ("10", "0")
    assert stock["batches"][0]["batch_number"] == "TB-001"
    # Quarantine needs a reason; release makes the stock available.
    bad = post(client, f"/batches/{pending}/quality", {"status": "quarantined"}, PROD)
    assert bad.status_code == 422
    assert (
        post(client, f"/batches/{pending}/quality", {"status": "released"}, WH).status_code == 403
    )
    ok(post(client, f"/batches/{pending}/quality", {"status": "released"}, PROD))
    assert availability(client, world["bottle"])["available"]["value"] == "10"
    # Expired stock is on hand but not available.
    old = make_batch(
        client,
        world,
        "TB-OLD",
        manufacture_date=(date.today() - timedelta(days=400)).isoformat(),
        expiry_date=(date.today() - timedelta(days=1)).isoformat(),
    )
    ok(receive(client, world["main"], world["bottle"], "4", old), 201)
    stock = availability(client, world["bottle"])
    assert (stock["on_hand"]["value"], stock["available"]["value"]) == ("14", "10")
    expired = next(b for b in stock["batches"] if b["batch_id"] == old)
    assert expired["expired"] is True
    dup = post(client, "/batches", {"product_id": world["product"], "batch_number": "tb-001"}, PROD)
    assert dup.status_code == 409


def test_batch_rules_on_receipt(client: TestClient, world: dict[str, Any]) -> None:
    batch = make_batch(client, world, "TB-002")
    no_batch = receive(client, world["main"], world["bottle"], "1")
    assert no_batch.status_code == 422
    assert receive(client, world["main"], world["bag"], "1", batch).status_code == 422
    wrong_unit = post(
        client,
        "/inventory/receipts",
        {
            "facility_id": world["main"],
            "variant_id": world["bag"],
            "quantity": {"value": "1", "unit": "kg"},
            "reference": "GRN-T1",
        },
        WH,
    )
    assert wrong_unit.status_code == 422


# --- ledger, transfers, adjustments --------------------------------------------------------------
def test_receipt_and_transfer_post_the_ledger(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    ok(receive(client, world["main"], world["bag"], "20"), 201)
    moved = ok(
        post(
            client,
            "/inventory/transfers",
            {
                "from_facility_id": world["main"],
                "to_facility_id": world["other"],
                "variant_id": world["bag"],
                "quantity": {"value": "8"},
            },
            ADMIN,
        ),
        201,
    )["movements"]
    assert [(m["movement_type"], m["direction"]) for m in moved] == [
        ("transfer_out", "out"),
        ("transfer_in", "in"),
    ]
    assert availability(client, world["bag"], facility_id=world["main"])["on_hand"]["value"] == "12"
    assert availability(client, world["bag"], facility_id=world["other"])["on_hand"]["value"] == "8"
    assert availability(client, world["bag"])["on_hand"]["value"] == "20"
    too_much = post(
        client,
        "/inventory/transfers",
        {
            "from_facility_id": world["main"],
            "to_facility_id": world["other"],
            "variant_id": world["bag"],
            "quantity": {"value": "13"},
        },
        ADMIN,
    )
    assert too_much.status_code == 409 and too_much.json()["code"] == "INSUFFICIENT_STOCK"
    ledger = get(client, "/inventory/movements", ADMIN, variant_id=world["bag"])
    assert ledger["meta"]["total"] == 3
    only_in = get(client, "/inventory/movements", ADMIN, movement_type="transfer_in")
    assert [m["facility_id"] for m in only_in["items"]] == [world["other"]]
    # The facility-scoped operator sees only their facility in the stock view.
    rows = get(client, "/inventory/stock", WH)["items"]
    assert {r["facility_id"] for r in rows} == {world["main"]}
    assert seed.audit_rows(schema_name="inventory", table_name="stock_movements", action="insert")


def test_adjustment_needs_another_approver(client: TestClient, world: dict[str, Any]) -> None:
    ok(receive(client, world["main"], world["bag"], "10"), 201)
    body = {
        "facility_id": world["main"],
        "variant_id": world["bag"],
        "direction": "out",
        "quantity": {"value": "3"},
        "reason": "Torn bags found in count (test)",
    }
    adj = ok(post(client, "/inventory/adjustments", body, PROD), 201)
    assert adj["status"] == "pending" and adj["adjustment_number"].startswith("ADJ/")
    # Nothing moves until it is approved.
    assert availability(client, world["bag"])["on_hand"]["value"] == "10"
    own = post(client, f"/inventory/adjustments/{adj['id']}/decide", {"decision": "approve"}, PROD)
    assert own.status_code == 403 and own.json()["code"] == "SELF_APPROVAL"
    assert (
        post(
            client, f"/inventory/adjustments/{adj['id']}/decide", {"decision": "reject"}, FIN
        ).status_code
        == 422
    )
    done = ok(
        post(client, f"/inventory/adjustments/{adj['id']}/decide", {"decision": "approve"}, FIN)
    )
    assert done["status"] == "approved" and done["movement_id"]
    assert availability(client, world["bag"])["on_hand"]["value"] == "7"
    again = post(client, f"/inventory/adjustments/{adj['id']}/decide", {"decision": "approve"}, FIN)
    assert again.status_code == 409
    # Requester can withdraw a pending one; others cannot.
    second = ok(post(client, "/inventory/adjustments", {**body, "direction": "in"}, PROD), 201)
    assert post(client, f"/inventory/adjustments/{second['id']}/cancel", None, WH).status_code in (
        403,
        404,
    )
    assert (
        ok(post(client, f"/inventory/adjustments/{second['id']}/cancel", None, PROD))["status"]
        == "cancelled"
    )
    too_big = post(client, "/inventory/adjustments", {**body, "quantity": {"value": "8"}}, PROD)
    assert too_big.status_code == 409 and too_big.json()["code"] == "INSUFFICIENT_STOCK"


# --- dispatches ----------------------------------------------------------------------------------
def dispatch_body(
    order: dict[str, Any], facility: str, lines: list[tuple[int, str, str | None]]
) -> dict[str, Any]:
    items = []
    for index, qty, batch in lines:
        item = {"order_item_id": order["items"][index]["id"], "quantity": {"value": qty}}
        if batch:
            item["batch_id"] = batch
        items.append(item)
    return {"order_id": order["id"], "facility_id": facility, "items": items}


def advance(
    client: TestClient, dispatch: dict[str, Any], step: str, who: dict[str, str] = LOG
) -> Any:
    return client.post(
        f"{API}/dispatches/{dispatch['id']}/status",
        json={"status": step},
        headers={**who, "If-Match": f'"{dispatch["version"]}"'},
    )


def test_dispatch_reserves_then_issues(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    batch = make_batch(client, world, "TB-D1")
    ok(receive(client, world["main"], world["bottle"], "10", batch), 201)
    ok(receive(client, world["main"], world["bag"], "6"), 201)
    order = confirmed_order(client, [(world["bottle"], "8"), (world["bag"], "6")])

    first = ok(
        post(
            client,
            "/dispatches",
            dispatch_body(order, world["main"], [(0, "5", batch), (1, "6", None)]),
            LOG,
        ),
        201,
    )
    assert first["status"] == "planned" and first["dispatch_number"].startswith("DS/")
    assert [i["reservation_status"] for i in first["items"]] == ["active", "active"]
    stock = availability(client, world["bottle"])
    assert (stock["on_hand"]["value"], stock["reserved"]["value"], stock["available"]["value"]) == (
        "10",
        "5",
        "5",
    )
    fulfil = get(client, f"/sales-orders/{order['id']}/fulfilment", MGR)
    assert [
        (ln["in_open_dispatches"]["value"], ln["remaining"]["value"]) for ln in fulfil["lines"]
    ] == [("5", "3"), ("6", "0")]

    # Cannot over-dispatch the order line, nor cancel or amend the order while dispatches exist.
    over = post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "4", batch)]), LOG)
    assert over.status_code == 409 and over.json()["code"] == "EXCEEDS_ORDER_QUANTITY"
    cancel = post(client, f"/sales-orders/{order['id']}/cancel", {"reason": "test"}, MGR)
    assert cancel.status_code == 409 and cancel.json()["code"] == "ORDER_HAS_DISPATCHES"
    amend = post(client, f"/sales-orders/{order['id']}/amend", {"reason": "test"}, MGR)
    assert amend.json()["code"] == "ORDER_HAS_DISPATCHES"

    # Forward only.
    first = ok(advance(client, first, "packed"))
    assert advance(client, first, "picking").status_code == 409
    first = ok(advance(client, first, "dispatched"))
    assert first["status"] == "dispatched" and first["dispatched_at"]
    assert [i["reservation_status"] for i in first["items"]] == ["consumed", "consumed"]
    stock = availability(client, world["bottle"])
    assert (stock["on_hand"]["value"], stock["reserved"]["value"]) == ("5", "0")
    assert get(client, f"/sales-orders/{order['id']}", MGR)["status"] == "partially_fulfilled"
    issues = get(client, "/inventory/movements", ADMIN, movement_type="dispatch")["items"]
    assert {m["reference_number"] for m in issues} == {first["dispatch_number"]}

    second = ok(
        post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "3", batch)]), LOG),
        201,
    )
    ok(advance(client, second, "dispatched"))
    assert get(client, f"/sales-orders/{order['id']}", MGR)["status"] == "fulfilled"
    history = get(client, f"/dispatches/{first['id']}/status-history", LOG)["items"]
    assert [h["new_status"] for h in history] == ["planned", "packed", "dispatched"]
    assert seed.audit_rows(schema_name="logistics", table_name="dispatches", action="status_change")


def test_dispatch_stock_and_batch_checks(client: TestClient, world: dict[str, Any]) -> None:
    held = make_batch(client, world, "TB-Q1")
    ok(receive(client, world["main"], world["bottle"], "4", held), 201)
    order = confirmed_order(client, [(world["bottle"], "6")])
    short = post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "6", held)]), LOG)
    assert short.status_code == 409 and short.json()["code"] == "INSUFFICIENT_STOCK"
    missing = post(
        client, "/dispatches", dispatch_body(order, world["main"], [(0, "1", None)]), LOG
    )
    assert missing.status_code == 422

    d = ok(
        post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "4", held)]), LOG), 201
    )
    # Reserved stock cannot be transferred away.
    moved = post(
        client,
        "/inventory/transfers",
        {
            "from_facility_id": world["main"],
            "to_facility_id": world["other"],
            "variant_id": world["bottle"],
            "batch_id": held,
            "quantity": {"value": "1"},
        },
        ADMIN,
    )
    assert moved.status_code == 409
    # Quarantine after reservation blocks the dispatch at the dock.
    ok(
        post(
            client,
            f"/batches/{held}/quality",
            {"status": "quarantined", "note": "Retest (test)"},
            PROD,
        )
    )
    blocked = advance(client, d, "dispatched")
    assert blocked.status_code == 409 and blocked.json()["code"] == "BATCH_NOT_USABLE"
    # A held order cannot be dispatched either.
    ok(post(client, f"/batches/{held}/quality", {"status": "released"}, PROD))
    ok(post(client, f"/sales-orders/{order['id']}/hold", {"reason": "Credit check (test)"}, MGR))
    on_hold = advance(client, d, "dispatched")
    assert on_hold.status_code == 409 and on_hold.json()["code"] == "ORDER_NOT_DISPATCHABLE"
    ok(post(client, f"/sales-orders/{order['id']}/release", None, MGR))

    # Cancelling releases the reservation.
    d = get(client, f"/dispatches/{d['id']}", LOG)
    cancelled = ok(
        client.post(
            f"{API}/dispatches/{d['id']}/cancel",
            json={"reason": "Truck unavailable"},
            headers={**LOG, "If-Match": f'"{d["version"]}"'},
        )
    )
    assert cancelled["status"] == "cancelled"
    assert [i["reservation_status"] for i in cancelled["items"]] == ["cancelled"]
    assert availability(client, world["bottle"])["available"]["value"] == "4"
    assert advance(client, cancelled, "dispatched").status_code == 409
    ok(
        post(
            client,
            f"/sales-orders/{order['id']}/cancel",
            {"reason": "Customer cancelled (test)"},
            MGR,
        )
    )


def test_dispatch_permissions_and_queue(client: TestClient, world: dict[str, Any]) -> None:
    ok(receive(client, world["main"], world["bag"], "5"), 201)
    order = confirmed_order(client, [(world["bag"], "5")])
    body = dispatch_body(order, world["main"], [(0, "2", None)])
    assert post(client, "/dispatches", body, SALES).status_code == 403
    assert post(client, "/dispatches", body, WH2).status_code == 422  # other facility
    d = ok(post(client, "/dispatches", body, WH), 201)
    assert get(client, "/dispatches", WH)["meta"]["total"] == 1
    assert get(client, "/dispatches", WH2)["meta"]["total"] == 0
    assert client.get(f"{API}/dispatches/{d['id']}", headers=WH2).status_code == 404
    assert get(client, "/dispatches", LOG, order_id=order["id"])["items"][0]["id"] == d["id"]
    queue = get(client, "/dispatch-queue", LOG)["items"]
    entry = next(q for q in queue if q["order_id"] == order["id"])
    assert entry["lines"][0]["remaining"]["value"] == "3" and entry["dispatchable"] is True
    # Draft orders cannot be dispatched.
    customer = order["organisation_id"]
    draft = ok(
        post(
            client,
            "/sales-orders",
            {
                "organisation_id": customer,
                "items": [
                    {
                        "variant_id": world["bag"],
                        "quantity": {"value": "1"},
                        "unit_price": {"amount": "100"},
                    }
                ],
            },
            MGR,
        ),
        201,
    )
    refused = post(
        client,
        "/dispatches",
        {
            "order_id": draft["id"],
            "facility_id": world["main"],
            "items": [{"order_item_id": draft["items"][0]["id"], "quantity": {"value": "1"}}],
        },
        LOG,
    )
    assert refused.status_code == 409 and refused.json()["code"] == "ORDER_NOT_DISPATCHABLE"
    patched = ok(
        client.patch(
            f"{API}/dispatches/{d['id']}",
            json={"invoice_reference": "TEST-INV-1"},
            headers={**WH, "If-Match": f'"{d["version"]}"'},
        )
    )
    assert patched["invoice_reference"] == "TEST-INV-1"


def test_responses_match_spec(client: TestClient, world: dict[str, Any]) -> None:
    spec = yaml.safe_load(Path(SPEC_PATH).read_text())
    batch = make_batch(client, world, "TB-SPEC")
    ok(receive(client, world["main"], world["bottle"], "3", batch), 201)
    order = confirmed_order(client, [(world["bottle"], "2")])
    ok(
        post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "2", batch)]), LOG),
        201,
    )
    checks = {
        "FacilityList": get(client, "/facilities", ADMIN),
        "BatchPage": get(client, "/batches", ADMIN),
        "StockAvailability": availability(client, world["bottle"], product_id=world["product"]),
        "DispatchPage": get(client, "/dispatches", LOG),
    }
    errors = {}
    for name, body in checks.items():
        found = [e.message for e in validator(spec, name).iter_errors(body)]
        if found:
            errors[name] = found[:5]
    assert not errors, errors
