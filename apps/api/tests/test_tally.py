"""TallyPrime integration core (phase 5, ADR 0009).

Fictional test data only: the Tally company, ledgers, GUIDs, GSTINs, invoice numbers and
amounts are made up. Nothing here reflects GBO's real Tally data, which has not been
inspected yet (D13).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
import yaml
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from test_contract import SPEC_PATH, validator
from test_inventory import (  # noqa: F401 - `world` is a fixture
    ADMIN,
    API,
    LOG,
    MGR,
    advance,
    confirmed_order,
    dispatch_body,
    get,
    ok,
    post,
    receive,
    world,
)

from conftest import Seeder, as_employee
from gbo_api.modules.tally import connector as proto
from gbo_api.modules.tally import importer
from gbo_worker import jobs

FIN = as_employee("FIN")
AUD = as_employee("AUD")
ALL_SCOPES = ["ledgers", "sales_invoices", "receipts", "credit_notes", "outstanding"]
GSTIN = "24ZZZZZ0000Z1Z9"  # fictional, pattern-valid only


def bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


def relay(engine: sa.Engine) -> dict[str, Any]:
    factory = sessionmaker(engine, expire_on_commit=False)
    return jobs.relay_outbox(factory, {proto.IMPORT_TOPIC: importer.outbox_handler()})


@pytest.fixture
def tally(client: TestClient, seed: Seeder) -> dict[str, Any]:
    """A connector (with its one-time credential) serving one fictional Tally company."""
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("FIN", roles=("finance",))
    seed.employee("AUD", roles=("auditor",))
    seed.employee("MGR", roles=("sales_manager",))
    created = ok(
        post(client, "/tally/connectors", {"connector_name": "Test Office PC"}, ADMIN), 201
    )
    company = ok(
        post(
            client,
            "/tally/companies",
            {
                "connector_id": created["connector"]["id"],
                "tally_company_name": "Test Agro Pvt Ltd (Fictional)",
                "tally_company_guid": "test-company-guid-1",
                "financial_year_start": "2026-04-01",
                "financial_year_end": "2027-03-31",
                "is_primary": True,
            },
            ADMIN,
        ),
        201,
    )
    return {
        "connector": created["connector"],
        "credential": created["credential"],
        "auth": bearer(created["credential"]),
        "company": company,
    }


def request_sync(client: TestClient, company_id: str, **extra: Any) -> Any:
    body = {"tally_company_id": company_id, "data_scope": ALL_SCOPES, **extra}
    return post(client, "/tally/sync-runs", body, FIN)


def lease(client: TestClient, auth: dict[str, str]) -> Any:
    return ok(client.get(f"{API}/tally/connector/jobs/next", headers=auth))["job"]


def upload(
    client: TestClient, auth: dict[str, str], job_id: str, no: int, kind: str, records: list[Any]
) -> Any:
    return client.post(
        f"{API}/tally/connector/jobs/{job_id}/batches",
        json={
            "batch_no": no,
            "schema_version": "gbo.tally.v1",
            "record_type": kind,
            "records": records,
        },
        headers=auth,
    )


def result(client: TestClient, auth: dict[str, str], job_id: str, **body: Any) -> Any:
    payload = {"status": "succeeded", "completed_at": datetime.now(UTC).isoformat(), **body}
    return client.post(f"{API}/tally/connector/jobs/{job_id}/result", json=payload, headers=auth)


def invoice(guid: str, number: str, amount: str, **extra: Any) -> dict[str, Any]:
    return {
        "guid": guid,
        "voucher_type": "Sales",
        "voucher_number": number,
        "voucher_date": "2026-11-20",
        "party_ledger_guid": "test-ledger-a",
        "party_ledger_name": "Test Dealer A (Fictional)",
        "amount": amount,
        "due_date": "2026-12-20",
        **extra,
    }


LEDGERS = [
    {
        "guid": "test-ledger-a",
        "name": "Test Dealer A (Fictional)",
        "parent_group": "Sundry Debtors",
        "gstin": GSTIN,
    },
    {
        "guid": "test-ledger-b",
        "name": "Test Dealer B (Fictional)",
        "parent_group": "Sundry Debtors",
    },
]


# --- permissions and credentials --------------------------------------------------------------
def test_permissions(client: TestClient, tally: dict[str, Any]) -> None:
    company = tally["company"]["id"]
    for path in (
        "/tally/sync-runs",
        "/tally/companies",
        "/tally/ledger-maps",
        "/tally/outstanding",
    ):
        assert client.get(f"{API}{path}", headers=MGR).status_code == 403
        assert client.get(f"{API}{path}", headers=AUD).status_code == 200
    assert request_sync(client, company).status_code == 202
    assert post(client, "/tally/sync-runs", {"tally_company_id": company}, AUD).status_code == 403
    assert post(client, "/tally/connectors", {"connector_name": "X"}, FIN).status_code == 403
    listed = get(client, "/tally/connectors", FIN)["items"][0]
    assert "credential" not in listed and "credential_hash" not in str(listed)
    assert listed["health"] == "never_seen"


def test_connector_authentication(client: TestClient, tally: dict[str, Any], seed: Seeder) -> None:
    url = f"{API}/tally/connector/jobs/next"
    assert tally["credential"].startswith("gtc_")
    stored = seed.scalar("SELECT credential_hash FROM integration.tally_connectors")
    assert tally["credential"] not in stored  # only the hash is stored
    assert client.get(url).status_code == 401
    assert client.get(url, headers=bearer("gtc_not-a-real-credential")).status_code == 401
    assert client.get(url, headers=FIN).status_code == 401  # an employee is not a connector
    assert seed.audit_rows(table_name="tally_connectors", action="deny")

    beat = {
        "connector_id": tally["connector"]["id"],
        "version": "0.1.0-test",
        "status": "online",
        "tally_company_names": ["Test Agro Pvt Ltd (Fictional)"],
        "observed_at": datetime.now(UTC).isoformat(),
        "diagnostics": {"tally_reachable": True},
    }
    status = ok(client.post(f"{API}/tally/connector/heartbeat", json=beat, headers=tally["auth"]))
    assert status["accepted"] and status["next_poll_after_seconds"] == proto.POLL_SECONDS
    other = {**beat, "connector_id": str(uuid.uuid4())}
    refused = client.post(f"{API}/tally/connector/heartbeat", json=other, headers=tally["auth"])
    assert refused.status_code == 403 and refused.json()["code"] == "CONNECTOR_MISMATCH"
    seen = get(client, "/tally/connectors", FIN)["items"][0]
    assert seen["health"] == "online" and seen["reported_companies"] == beat["tally_company_names"]

    # Rotation: the old credential works for a grace period, then revocation stops both.
    cid = tally["connector"]["id"]
    rotated = client.post(
        f"{API}/tally/connectors/{cid}/rotate-credential",
        headers={**ADMIN, "If-Match": f'"{seen["version"]}"'},
    )
    assert rotated.status_code == 200 and rotated.headers["Cache-Control"] == "no-store"
    new = bearer(rotated.json()["credential"])
    assert client.get(url, headers=new).status_code == 200
    assert client.get(url, headers=tally["auth"]).status_code == 200
    assert rotated.json()["connector"]["previous_credential_valid_until"]

    run = ok(request_sync(client, tally["company"]["id"]), 202)
    revoked = ok(
        post(client, f"/tally/connectors/{cid}/revoke", {"reason": "Test PC retired"}, ADMIN)
    )
    assert revoked["status"] == "revoked" and revoked["health"] == "revoked"
    assert client.get(url, headers=new).status_code == 401
    assert client.get(url, headers=tally["auth"]).status_code == 401
    assert get(client, f"/tally/sync-runs/{run['id']}", FIN)["status"] == "cancelled"
    again = request_sync(client, tally["company"]["id"])
    assert again.status_code == 409 and again.json()["code"] == "CONNECTOR_REVOKED"


def test_company_rules(client: TestClient, tally: dict[str, Any]) -> None:
    connector = tally["connector"]["id"]
    second = post(
        client,
        "/tally/companies",
        {"connector_id": connector, "tally_company_name": "Second (Fictional)", "is_primary": True},
        ADMIN,
    )
    assert second.status_code == 409 and second.json()["code"] == "PRIMARY_EXISTS"
    dup = post(
        client,
        "/tally/companies",
        {"connector_id": connector, "tally_company_name": "test agro pvt ltd (fictional)"},
        ADMIN,
    )
    assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE_COMPANY"
    company = tally["company"]
    patched = client.patch(
        f"{API}/tally/companies/{company['id']}",
        json={"allowed_scopes": ["ledgers", "sales_invoices"]},
        headers={**ADMIN, "If-Match": f'"{company["version"]}"'},
    )
    assert ok(patched)["allowed_scopes"] == ["ledgers", "sales_invoices"]
    refused = request_sync(client, company["id"], data_scope=["ledgers", "outstanding"])
    assert refused.status_code == 403 and refused.json()["code"] == "SCOPE_NOT_ALLOWED"
    vouchers = request_sync(client, company["id"], data_scope=["vouchers"])
    assert vouchers.status_code == 422
    # No scope means everything the company is approved for.
    run = ok(request_sync(client, company["id"], data_scope=[]), 202)
    assert run["data_scope"] == ["ledgers", "sales_invoices"]
    stale = client.patch(
        f"{API}/tally/companies/{company['id']}",
        json={"is_active": False},
        headers={**ADMIN, "If-Match": f'"{company["version"]}"'},
    )
    assert stale.status_code == 412


# --- the sync flow ------------------------------------------------------------------------
def test_sync_import_and_mapping(
    client: TestClient, tally: dict[str, Any], seed: Seeder, engine: sa.Engine
) -> None:
    auth = tally["auth"]
    dealer = ok(
        post(
            client,
            "/organisations",
            {"name": "Test Dealer A (Fictional)", "organisation_type": "dealer", "gstin": GSTIN},
            MGR,
        ),
        201,
    )
    run = ok(request_sync(client, tally["company"]["id"], from_date="2026-11-01"), 202)
    assert run["status"] == "queued" and run["data_scope"] == ALL_SCOPES
    busy = request_sync(client, tally["company"]["id"])
    assert busy.status_code == 409 and busy.json()["code"] == "SYNC_IN_PROGRESS"

    job = lease(client, auth)
    assert job["job_type"] == "export_tally_data"
    # The payload says what to read, never how: no commands, queries or XML.
    assert set(job["payload"]) == {
        "schema_version",
        "tally_company_name",
        "tally_company_guid",
        "data_scope",
        "from_date",
        "to_date",
        "mode",
        "max_batch_records",
    }
    assert lease(client, auth) is None
    assert get(client, f"/tally/sync-runs/{run['id']}", FIN)["status"] == "running"

    jid = job["id"]
    ok(upload(client, auth, jid, 1, "ledgers", LEDGERS), 201)
    bad = {"guid": "test-inv-bad", "voucher_type": "Sales"}  # missing required fields
    invoices = [
        invoice("test-inv-1", "TST/001", "1180.00"),
        invoice("test-inv-2", "TST/002", "590.50"),
        bad,
    ]
    ok(upload(client, auth, jid, 2, "sales_invoices", invoices), 201)
    again = ok(upload(client, auth, jid, 2, "sales_invoices", invoices), 200)
    assert again["duplicate"] is True
    changed = upload(client, auth, jid, 2, "sales_invoices", invoices[:1])
    assert changed.status_code == 409 and changed.json()["code"] == "BATCH_CONFLICT"
    receipt = {
        "guid": "test-rct-1",
        "voucher_type": "Receipt",
        "voucher_number": "RCT/001",
        "voucher_date": "2026-11-25",
        "party_ledger_guid": "test-ledger-a",
        "party_ledger_name": "Test Dealer A (Fictional)",
        "amount": "1000.00",
        "allocations": [{"bill_reference": "TST/001", "amount": "1000.00"}],
    }
    ok(upload(client, auth, jid, 3, "receipts", [receipt]), 201)
    credit = {
        "guid": "test-cn-1",
        "voucher_type": "Credit Note",
        "voucher_number": "CN/001",
        "voucher_date": "2026-11-26",
        "party_ledger_guid": "test-ledger-b",
        "party_ledger_name": "Test Dealer B (Fictional)",
        "amount": "90.50",
        "against_bill_reference": "TST/002",
    }
    ok(upload(client, auth, jid, 4, "credit_notes", [credit]), 201)
    bills = [
        {
            "as_of_date": "2026-12-01",
            "party_ledger_guid": "test-ledger-a",
            "party_ledger_name": "Test Dealer A (Fictional)",
            "bill_reference": "TST/001",
            "bill_date": "2026-11-20",
            "due_date": "2026-11-30",
            "original_amount": "1180.00",
            "pending_amount": "180.00",
        },
        {
            "as_of_date": "2026-12-01",
            "party_ledger_guid": "test-ledger-b",
            "party_ledger_name": "Test Dealer B (Fictional)",
            "bill_reference": "TST/002",
            "due_date": "2026-12-20",
            "pending_amount": "500.00",
        },
    ]
    ok(upload(client, auth, jid, 5, "outstanding", bills), 201)

    totals = [
        {"record_type": "ledgers", "count": 2},
        {"record_type": "sales_invoices", "count": 3, "amount": "1770.50"},
        {"record_type": "receipts", "count": 1, "amount": "1000.00"},
        {"record_type": "outstanding", "count": 2, "amount": "680.00"},
    ]
    assert result(client, auth, jid, records_read=9, control_totals=totals).status_code == 202
    # A repeated result (e.g. a retry after a lost response) is accepted and changes nothing.
    assert result(client, auth, jid, records_read=9).status_code == 202
    late = upload(client, auth, jid, 6, "ledgers", LEDGERS)
    assert late.status_code == 409 and late.json()["code"] == "JOB_NOT_LEASED"
    assert relay(engine)["sent"] == 1

    done = get(client, f"/tally/sync-runs/{run['id']}", FIN)
    assert done["status"] == "partial" and done["records_rejected"] == 1
    assert (done["records_read"], done["records_created"]) == (9, 8)
    recon = {r["record_type"]: r for r in done["reconciliation"]}
    assert recon["ledgers"]["status"] == "matched"
    assert recon["sales_invoices"]["status"] == "mismatch"  # 3 sent, 1 rejected
    assert recon["sales_invoices"]["actual_amount"] == "1770.50"
    assert recon["receipts"]["status"] == "matched"
    assert recon["credit_notes"]["status"] == "not_checked"
    assert recon["outstanding"]["status"] == "matched"
    assert [b["batch_no"] for b in done["batches"]] == [1, 2, 3, 4, 5]
    errors = get(client, "/tally/sync-errors", FIN, sync_run_id=run["id"], open_only=True)
    assert [(e["error_code"], e["external_record_key"]) for e in errors["items"]] == [
        ("INVALID_RECORD", "test-inv-bad")
    ]
    assert "Sales" not in errors["items"][0]["error_message"]  # values are not echoed

    # Ledgers: one suggested by GSTIN, none mapped automatically.
    ledgers = {
        x["tally_guid"]: x
        for x in get(client, "/tally/ledger-maps", FIN, tally_company_id=tally["company"]["id"])[
            "items"
        ]
    }
    a = ledgers["test-ledger-a"]
    assert a["mapping_status"] == "suggested" and a["suggestion_reason"] == "Same GSTIN"
    assert a["suggested_organisation"]["id"] == dealer["id"] and "organisation" not in a
    assert ledgers["test-ledger-b"]["mapping_status"] == "unmapped"
    unlinked = get(client, "/tally/invoices", FIN, organisation_id=dealer["id"])
    assert unlinked["meta"]["total"] == 0

    stale = client.post(
        f"{API}/tally/ledger-maps/{a['id']}/confirm",
        json={"organisation_id": dealer["id"]},
        headers={**FIN, "If-Match": '"99"'},
    )
    assert stale.status_code == 412
    assert (
        client.post(
            f"{API}/tally/ledger-maps/{a['id']}/confirm",
            json={"organisation_id": dealer["id"]},
            headers=AUD,
        ).status_code
        == 403
    )
    confirmed = ok(
        client.post(
            f"{API}/tally/ledger-maps/{a['id']}/confirm",
            json={"organisation_id": dealer["id"]},
            headers={**FIN, "If-Match": f'"{a["version"]}"'},
        )
    )
    assert confirmed["mapping_status"] == "confirmed" and confirmed["mapped_by"]
    linked = get(client, "/tally/invoices", FIN, organisation_id=dealer["id"])
    assert [i["invoice_number"] for i in linked["items"]] == ["TST/001", "TST/002"]
    assert linked["items"][0]["financial_year"] == "2026-27"
    assert linked["items"][0]["amount"] == {"amount": "1180.00", "currency": "INR"}
    receipts = get(client, "/tally/receipts", FIN, organisation_id=dealer["id"])["items"]
    assert receipts[0]["allocations"] == [
        {"bill_reference": "TST/001", "amount": {"amount": "1000.00", "currency": "INR"}}
    ]
    notes = get(client, "/tally/credit-notes", FIN)["items"]
    assert notes[0]["against_bill_reference"] == "TST/002" and "organisation" not in notes[0]
    owed = get(client, "/tally/outstanding", FIN)
    assert owed["as_of_date"] == "2026-12-01" and owed["provisional"] is True
    assert owed["total_pending"] == {"amount": "680.00", "currency": "INR"}
    assert owed["items"][0]["organisation"]["id"] == dealer["id"]
    overdue = get(client, "/tally/outstanding", FIN, overdue_only=True)
    assert [i["bill_reference"] for i in overdue["items"]] == ["TST/001"]

    error_id = errors["items"][0]["id"]
    resolved = ok(
        post(client, f"/tally/sync-errors/{error_id}/resolve", {"note": "Fixed in Tally"}, FIN)
    )
    assert resolved["resolved_by"]["employee_code"] == "FIN"
    twice = post(client, f"/tally/sync-errors/{error_id}/resolve", {"note": "again"}, FIN)
    assert twice.status_code == 409

    # Second sync: one invoice changed in Tally, one unchanged. History is kept by GUID.
    run2 = ok(request_sync(client, tally["company"]["id"], data_scope=["sales_invoices"]), 202)
    job2 = lease(client, auth)
    upd = [invoice("test-inv-1", "TST/001", "1200.00"), invoice("test-inv-2", "TST/002", "590.50")]
    ok(upload(client, auth, job2["id"], 1, "sales_invoices", upd), 201)
    assert result(client, auth, job2["id"]).status_code == 202
    relay(engine)
    second = get(client, f"/tally/sync-runs/{run2['id']}", FIN)
    assert second["status"] == "succeeded"
    assert (second["records_created"], second["records_updated"]) == (0, 1)
    assert second["reconciliation"][0]["status"] == "not_checked"
    rows = seed.scalar(
        "SELECT count(*) FROM finance.invoice_snapshots WHERE tally_guid = 'test-inv-1'"
    )
    assert rows == 2
    current = get(client, "/tally/invoices", FIN, q="tst/001")["items"]
    assert len(current) == 1 and current[0]["amount"]["amount"] == "1200.00"
    assert current[0]["organisation"]["id"] == dealer["id"]  # mapping carried to the new version

    # Unmapping re-points the current snapshots at no customer.
    a = get(client, "/tally/ledger-maps", FIN, status="confirmed")["items"][0]
    ok(post(client, f"/tally/ledger-maps/{a['id']}/unmap", {"reason": "Wrong customer"}, FIN))
    assert get(client, "/tally/invoices", FIN, organisation_id=dealer["id"])["meta"]["total"] == 0
    assert seed.audit_rows(table_name="tally_ledger_maps", action="update")
    assert seed.audit_rows(table_name="tally_sync_runs", actor_type="integration")


def test_lease_expiry_and_cancel(
    client: TestClient, tally: dict[str, Any], seed: Seeder, engine: sa.Engine
) -> None:
    auth = tally["auth"]
    run = ok(request_sync(client, tally["company"]["id"]), 202)
    first = lease(client, auth)
    for attempt in (2, 3):
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE integration.tally_connector_jobs "
                    "SET lease_expires_at = now() - interval '1 minute'"
                )
            )
        again = lease(client, auth)
        assert again["id"] == first["id"]
        assert seed.scalar("SELECT attempts FROM integration.tally_connector_jobs") == attempt
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE integration.tally_connector_jobs "
                "SET lease_expires_at = now() - interval '1 minute'"
            )
        )
    assert lease(client, auth) is None
    failed = get(client, f"/tally/sync-runs/{run['id']}", FIN)
    assert failed["status"] == "failed" and "3 tries" in failed["error_summary"]
    gone = result(client, auth, first["id"])
    assert gone.status_code == 202  # already closed: accepted, nothing changes
    assert get(client, f"/tally/sync-runs/{run['id']}", FIN)["status"] == "failed"

    # Cancelling a running sync stops the connector's uploads.
    run2 = ok(request_sync(client, tally["company"]["id"]), 202)
    job = lease(client, auth)
    cancelled = ok(
        post(client, f"/tally/sync-runs/{run2['id']}/cancel", {"reason": "Wrong dates"}, FIN)
    )
    assert cancelled["status"] == "cancelled" and cancelled["job_status"] == "cancelled"
    refused = upload(client, auth, job["id"], 1, "ledgers", LEDGERS)
    assert refused.status_code == 409 and refused.json()["code"] == "JOB_NOT_LEASED"
    assert result(client, auth, job["id"]).status_code == 409
    twice = post(client, f"/tally/sync-runs/{run2['id']}/cancel", {"reason": "again"}, FIN)
    assert twice.status_code == 409


def test_connection_test_and_failure(client: TestClient, tally: dict[str, Any]) -> None:
    auth = tally["auth"]
    company = tally["company"]["id"]
    with_scope = request_sync(client, company, sync_type="test_connection")
    assert with_scope.status_code == 422
    run = ok(request_sync(client, company, sync_type="test_connection", data_scope=[]), 202)
    job = lease(client, auth)
    assert job["job_type"] == "test_connection" and job["payload"]["data_scope"] == []
    refused = upload(client, auth, job["id"], 1, "ledgers", LEDGERS)
    assert refused.status_code == 409 and refused.json()["code"] == "JOB_TAKES_NO_DATA"
    assert result(client, auth, job["id"]).status_code == 202
    assert get(client, f"/tally/sync-runs/{run['id']}", FIN)["status"] == "succeeded"

    run2 = ok(request_sync(client, company), 202)
    job2 = lease(client, auth)
    out = result(
        client,
        auth,
        job2["id"],
        status="failed",
        errors=[{"error_code": "TALLY_UNREACHABLE", "message": "Tally did not answer (test)."}],
    )
    assert out.status_code == 202
    failed = get(client, f"/tally/sync-runs/{run2['id']}", FIN)
    assert (
        failed["status"] == "failed" and failed["error_summary"] == "Tally did not answer (test)."
    )
    assert get(client, "/tally/companies", FIN)["items"][0].get("last_successful_sync_at") is None


def test_scope_and_other_connectors_jobs(
    client: TestClient, tally: dict[str, Any], seed: Seeder
) -> None:
    auth = tally["auth"]
    ok(request_sync(client, tally["company"]["id"], data_scope=["ledgers"]), 202)
    job = lease(client, auth)
    wrong = upload(client, auth, job["id"], 1, "sales_invoices", [])
    assert wrong.status_code == 422 and wrong.json()["code"] == "SCOPE_NOT_REQUESTED"
    other = ok(post(client, "/tally/connectors", {"connector_name": "Other PC"}, ADMIN), 201)
    stranger = bearer(other["credential"])
    assert upload(client, stranger, job["id"], 1, "ledgers", LEDGERS).status_code == 404
    assert result(client, stranger, job["id"]).status_code == 404
    assert lease(client, stranger) is None


# --- dispatch to invoice --------------------------------------------------------------------
def test_dispatch_invoice_reconciliation(
    client: TestClient,
    world: dict[str, Any],  # noqa: F811
    seed: Seeder,
    engine: sa.Engine,
) -> None:
    seed.employee("AUD", roles=("auditor",))
    created = ok(post(client, "/tally/connectors", {"connector_name": "Test PC"}, ADMIN), 201)
    company = ok(
        post(
            client,
            "/tally/companies",
            {"connector_id": created["connector"]["id"], "tally_company_name": "Fictional Co"},
            ADMIN,
        ),
        201,
    )
    auth = bearer(created["credential"])
    ok(receive(client, world["main"], world["bag"], "10"), 201)
    dispatched = []
    for ref in ("TST/INV/001", "TST/INV/404", None):
        order = confirmed_order(client, [(world["bag"], "1")])
        d = ok(
            post(client, "/dispatches", dispatch_body(order, world["main"], [(0, "1", None)]), LOG),
            201,
        )
        if ref:
            d = ok(
                client.patch(
                    f"{API}/dispatches/{d['id']}",
                    json={"invoice_reference": ref},
                    headers={**LOG, "If-Match": f'"{d["version"]}"'},
                )
            )
        dispatched.append(ok(advance(client, d, "dispatched")))
    ok(
        post(
            client,
            "/tally/sync-runs",
            {"tally_company_id": company["id"], "data_scope": ["sales_invoices"]},
            ADMIN,
        ),
        202,
    )
    job = lease(client, auth)
    ok(
        upload(
            client,
            auth,
            job["id"],
            1,
            "sales_invoices",
            [invoice("test-inv-d1", "tst/inv/001", "100.00")],
        ),
        201,
    )
    assert result(client, auth, job["id"]).status_code == 202
    relay(engine)
    report = get(client, "/tally/reconciliation/dispatch-invoices", AUD)
    assert report["counts"] == {"matched": 1, "not_in_tally": 1, "no_invoice_reference": 1}
    by_number = {r["dispatch_number"]: r for r in report["items"]}
    first = by_number[dispatched[0]["dispatch_number"]]
    assert first["match"] == "matched" and first["invoice"]["invoice_number"] == "tst/inv/001"
    only = get(client, "/tally/reconciliation/dispatch-invoices", AUD, match="not_in_tally")
    assert [r["invoice_reference"] for r in only["items"]] == ["TST/INV/404"]


# --- data rules -------------------------------------------------------------------------------
def test_one_current_snapshot_per_guid(
    client: TestClient, tally: dict[str, Any], engine: sa.Engine
) -> None:
    run = ok(request_sync(client, tally["company"]["id"]), 202)
    insert = sa.text(
        "INSERT INTO finance.invoice_snapshots (tally_company_id, tally_guid, voucher_type, "
        "financial_year, party_ledger_name, invoice_number, invoice_date, invoice_amount, "
        "content_hash, source_run_id) VALUES (:c, 'g-1', 'Sales', '2026-27', 'Test', "
        "'TST/1', '2026-11-01', 1, :h, :r)"
    )
    params = {"c": tally["company"]["id"], "r": run["id"]}
    with engine.begin() as conn:
        conn.execute(insert, {**params, "h": "a"})
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(insert, {**params, "h": "b"})
    # Voucher numbers restart each financial year: the same number in another year is fine.
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO finance.invoice_snapshots (tally_company_id, tally_guid, "
                "voucher_type, financial_year, party_ledger_name, invoice_number, invoice_date, "
                "invoice_amount, content_hash, source_run_id) VALUES (:c, 'g-2', 'Sales', "
                "'2027-28', 'Test', 'TST/1', '2027-05-01', 1, 'c', :r)"
            ),
            params,
        )


def test_payload_purge(client: TestClient, tally: dict[str, Any], engine: sa.Engine) -> None:
    ok(request_sync(client, tally["company"]["id"], data_scope=["ledgers"]), 202)
    job = lease(client, tally["auth"])
    ok(upload(client, tally["auth"], job["id"], 1, "ledgers", LEDGERS), 201)
    factory = sessionmaker(engine)
    with factory.begin() as session:
        assert importer.purge_payloads(session) == 0
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE integration.tally_payload_batches SET purge_after = now() - interval '1 day'"
            )
        )
    with factory.begin() as session:
        assert importer.purge_payloads(session) == 1
    with engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT payload, purged_at, sha256 FROM integration.tally_payload_batches")
        ).one()
    assert row.payload is None and row.purged_at is not None and row.sha256


def test_responses_match_spec(client: TestClient, tally: dict[str, Any]) -> None:
    spec = yaml.safe_load(Path(SPEC_PATH).read_text())
    run = ok(request_sync(client, tally["company"]["id"]), 202)
    validator(spec, "SyncRun").validate(run)
    validator(spec, "SyncRunPage").validate(get(client, "/tally/sync-runs", FIN))
    beat = {
        "connector_id": tally["connector"]["id"],
        "version": "0.1.0-test",
        "status": "degraded",
        "observed_at": datetime.now(UTC).isoformat(),
    }
    status = ok(client.post(f"{API}/tally/connector/heartbeat", json=beat, headers=tally["auth"]))
    validator(spec, "ConnectorStatus").validate(status)
    envelope = ok(client.get(f"{API}/tally/connector/jobs/next", headers=tally["auth"]))
    validator(spec, "ConnectorJobEnvelope").validate(envelope)
    empty = ok(client.get(f"{API}/tally/connector/jobs/next", headers=tally["auth"]))
    assert empty == {"job": None}
    validator(spec, "ConnectorJobEnvelope").validate(empty)
