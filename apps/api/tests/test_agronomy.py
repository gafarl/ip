"""Farms, farmer cases and reviewed recommendations (phase 6b, ADR 0011).

Fictional placeholder data only: no real agronomy advice, doses or product claims.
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
AGRO = as_employee("AGRO")
AGRO2 = as_employee("AGRO2")
TECH = as_employee("TECH")
SALES = as_employee("SALES")
AUDIT = as_employee("AUDIT")

PLACEHOLDER = "PLACEHOLDER advice text for testing only"


def post(client: TestClient, path: str, body: Any, who: dict[str, str]) -> Any:
    return client.post(f"{API}{path}", json=body, headers={**who, "Idempotency-Key": idem_key()})


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def error(response: Any, status: int, code: str | None = None) -> None:
    assert response.status_code == status, response.text
    if code:
        assert response.json()["code"] == code, response.text


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'"{version}"'}


@pytest.fixture
def world(client: TestClient, seed: Seeder) -> dict[str, Any]:
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("AGRO", roles=("agronomist",))
    seed.employee("AGRO2", roles=("agronomist",))
    seed.employee("TECH", roles=("technical_reviewer",))
    seed.employee("SALES", roles=("sales_executive",), scope=("assigned_records", None))
    seed.employee("AUDIT", roles=("auditor",))
    org = ok(
        post(
            client,
            "/organisations",
            {"name": f"Test Orchard {uuid.uuid4().hex[:6]}", "organisation_type": "farmer"},
            ADMIN,
        ),
        201,
    )
    return {
        "org": org["id"],
        "me": seed.scalar("SELECT id FROM core.employees WHERE employee_code='AGRO'"),
    }


def new_farm(client: TestClient, w: dict[str, Any], **extra: Any) -> dict[str, Any]:
    body = {
        "organisation_id": w["org"],
        "farm_name": "Test Farm",
        "primary_crop": "TestCrop",
        "attributes": {"soil_note": "placeholder"},
        **extra,
    }
    return ok(post(client, "/agronomy/farms", body, AGRO), 201)


def new_case(client: TestClient, w: dict[str, Any], **extra: Any) -> dict[str, Any]:
    body = {
        "organisation_id": w["org"],
        "crop": "TestCrop",
        "problem_summary": "Placeholder problem",
        **extra,
    }
    return ok(post(client, "/agronomy/cases", body, AGRO), 201)


def new_reco(
    client: TestClient, case_id: str, who: dict[str, str] = AGRO, **extra: Any
) -> dict[str, Any]:
    body = {"recommendation_text": PLACEHOLDER, **extra}
    return ok(post(client, f"/agronomy/cases/{case_id}/recommendations", body, who), 201)


# --- farms -----------------------------------------------------------------------------------
def test_farm_create_edit_and_filters(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    farm = new_farm(client, world, area="2.5", area_uom="acre", latitude="10.1", longitude="20.2")
    assert farm["attributes"] == {"soil_note": "placeholder"}
    assert farm["created_by"]["employee_code"] == "AGRO"
    got = client.get(f"{API}/agronomy/farms/{farm['id']}", headers=AGRO)
    version = ok(got)["version"]
    assert got.headers["ETag"] == f'"{version}"'
    edited = ok(
        client.patch(
            f"{API}/agronomy/farms/{farm['id']}",
            json={"irrigation_source": "placeholder source", "attributes": {"k": 1}},
            headers={**AGRO, **match(version)},
        )
    )
    assert edited["irrigation_source"] == "placeholder source" and edited["version"] == version + 1
    error(
        client.patch(
            f"{API}/agronomy/farms/{farm['id']}",
            json={"farm_name": "Stale"},
            headers={**AGRO, **match(version)},
        ),
        412,
    )
    page = ok(client.get(f"{API}/agronomy/farms", headers=AUDIT, params={"crop": "testcrop"}))
    assert [f["id"] for f in page["items"]] == [farm["id"]]
    assert seed.audit_rows(table_name="farms")


def test_farm_validation(client: TestClient, world: dict[str, Any]) -> None:
    error(
        post(client, "/agronomy/farms", {"organisation_id": world["org"], "area": "1"}, AGRO), 422
    )
    error(
        post(
            client,
            "/agronomy/farms",
            {"organisation_id": world["org"], "latitude": "95", "longitude": "1"},
            AGRO,
        ),
        422,
    )
    error(post(client, "/agronomy/farms", {"organisation_id": str(uuid.uuid4())}, AGRO), 422)
    bad = {"organisation_id": world["org"], "attributes": {"Bad Key": "x"}}
    error(post(client, "/agronomy/farms", bad, AGRO), 422)
    nested = {"organisation_id": world["org"], "attributes": {"k": {"a": 1}}}
    error(post(client, "/agronomy/farms", nested, AGRO), 422)


def test_permissions_per_role(client: TestClient, world: dict[str, Any]) -> None:
    farm_body = {"organisation_id": world["org"]}
    error(post(client, "/agronomy/farms", farm_body, TECH), 403)
    error(post(client, "/agronomy/farms", farm_body, AUDIT), 403)
    error(client.get(f"{API}/agronomy/farms", headers=SALES), 403)
    ok(client.get(f"{API}/agronomy/farms", headers=AUDIT))
    case = new_case(client, world)
    error(
        post(
            client,
            f"/agronomy/cases/{case['id']}/recommendations",
            {"recommendation_text": "x"},
            TECH,
        ),
        403,
    )


# --- cases -----------------------------------------------------------------------------------
def test_case_numbering_and_crop_attributes(client: TestClient, world: dict[str, Any]) -> None:
    farm = new_farm(client, world)
    a = new_case(
        client,
        world,
        farm_id=farm["id"],
        symptoms=["placeholder symptom"],
        attributes={"history_note": "placeholder", "pump_capacity_litres": 5.5},
    )
    b = new_case(client, world, crop="OtherCrop")
    assert a["case_number"].startswith("AG/") and a["case_number"].endswith("/000001")
    assert b["case_number"].endswith("/000002")
    assert a["status"] == "open" and a["farm_name"] == "Test Farm"
    assert a["attributes"]["pump_capacity_litres"] == 5.5 and a["symptoms"] == [
        "placeholder symptom"
    ]
    page = ok(client.get(f"{API}/agronomy/cases", headers=AUDIT, params={"crop": "othercrop"}))
    assert [c["id"] for c in page["items"]] == [b["id"]]


def test_case_checks_farm_and_assignee(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    other = ok(
        post(
            client, "/organisations", {"name": "Test Other", "organisation_type": "farmer"}, ADMIN
        ),
        201,
    )
    farm = new_farm(client, world)
    body = {
        "organisation_id": other["id"],
        "crop": "C",
        "problem_summary": "p",
        "farm_id": farm["id"],
    }
    error(post(client, "/agronomy/cases", body, AGRO), 422)
    seed.employee("GONE", status="exited")
    gone = str(seed.scalar("SELECT id FROM core.employees WHERE employee_code='GONE'"))
    error(
        post(
            client,
            "/agronomy/cases",
            {**body, "organisation_id": world["org"], "farm_id": None, "assigned_to": gone},
            AGRO,
        ),
        422,
    )


def test_case_assignment_and_status_moves(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    me = str(world["me"])
    assigned = ok(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"assigned_to": me},
            headers={**AGRO, **match(case["version"])},
        )
    )
    assert assigned["status"] == "assigned" and assigned["assigned_to"]["id"] == me
    # recommendation_given cannot be set by hand
    error(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"status": "recommendation_given"},
            headers={**AGRO, **match(assigned["version"])},
        ),
        422,
    )
    done = ok(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"status": "resolved"},
            headers={**AGRO, **match(assigned["version"])},
        )
    )
    assert done["status"] == "resolved" and done["resolved_at"]
    closed = ok(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"status": "closed"},
            headers={**AGRO, **match(done["version"])},
        )
    )
    error(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"status": "investigating"},
            headers={**AGRO, **match(closed["version"])},
        ),
        409,
        "CASE_CLOSED",
    )
    error(
        post(
            client,
            f"/agronomy/cases/{case['id']}/recommendations",
            {"recommendation_text": "x"},
            AGRO,
        ),
        409,
        "CASE_CLOSED",
    )


def test_invalid_case_transition(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    error(
        client.patch(
            f"{API}/agronomy/cases/{case['id']}",
            json={"status": "follow_up"},
            headers={**AGRO, **match(case["version"])},
        ),
        409,
        "INVALID_TRANSITION",
    )


# --- recommendations and review --------------------------------------------------------------
def test_recommendation_starts_pending_with_server_derived_author(
    client: TestClient, world: dict[str, Any]
) -> None:
    case = new_case(client, world)
    product = ok(
        post(
            client,
            "/products",
            {"sku": "TEST-AGRO", "name": "Test Product", "base_unit": "kg"},
            ADMIN,
        ),
        201,
    )
    reco = new_reco(
        client,
        case["id"],
        items=[{"product_id": product["id"], "dose": "PLACEHOLDER dose", "timing": "placeholder"}],
        safety_notes="Placeholder safety note",
        source_references=["PLACEHOLDER source"],
        ai_generated=True,
    )
    assert reco["review_status"] == "pending_review"
    assert reco["author"]["employee_code"] == "AGRO"
    assert reco["ai_generated"] is True
    assert reco["items"][0]["product_name"] == "Test Product"
    assert reco["case_number"] == case["case_number"]
    detail = ok(client.get(f"{API}/agronomy/cases/{case['id']}", headers=TECH))
    assert detail["pending_review_count"] == 1 and detail["status"] == "open"


@pytest.mark.parametrize(
    "field,value",
    [
        ("author_id", str(uuid.uuid4())),
        ("recommended_by", str(uuid.uuid4())),
        ("review_status", "approved"),
        ("reviewed_by", str(uuid.uuid4())),
    ],
)
def test_client_cannot_set_author_or_review_status(
    client: TestClient, world: dict[str, Any], field: str, value: str
) -> None:
    case = new_case(client, world)
    body = {"recommendation_text": PLACEHOLDER, field: value}
    error(post(client, f"/agronomy/cases/{case['id']}/recommendations", body, AGRO), 422)


def test_unknown_product_rejected(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    body = {"recommendation_text": "x", "items": [{"product_id": str(uuid.uuid4())}]}
    error(post(client, f"/agronomy/cases/{case['id']}/recommendations", body, AGRO), 422)


def test_author_cannot_review_even_with_permission(
    client: TestClient, world: dict[str, Any]
) -> None:
    # super_admin holds both write and review; still cannot approve their own
    case = new_case(client, world)
    reco = new_reco(client, case["id"], who=ADMIN)
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**ADMIN, **match(reco["version"])},
        ),
        409,
        "SELF_REVIEW",
    )
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/reject",
            json={"reason": "x"},
            headers={**ADMIN, **match(reco["version"])},
        ),
        409,
        "SELF_REVIEW",
    )


def test_agronomist_cannot_review(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**AGRO2, **match(reco["version"])},
        ),
        403,
    )


def test_reviewer_approves_and_case_moves(
    client: TestClient, world: dict[str, Any], seed: Seeder
) -> None:
    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    approved = ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            json={"note": "Placeholder review note"},
            headers={**TECH, **match(reco["version"])},
        )
    )
    assert approved["review_status"] == "approved"
    assert approved["reviewed_by"]["employee_code"] == "TECH" and approved["reviewed_at"]
    assert (
        ok(client.get(f"{API}/agronomy/cases/{case['id']}", headers=TECH))["status"]
        == "recommendation_given"
    )
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**TECH, **match(approved["version"])},
        ),
        409,
        "INVALID_STATUS",
    )
    rows = seed.audit_rows(table_name="case_recommendations", action="status_change")
    assert len(rows) == 1


def test_reject_needs_reason_and_keeps_case_status(
    client: TestClient, world: dict[str, Any]
) -> None:
    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/reject",
            json={},
            headers={**TECH, **match(reco["version"])},
        ),
        422,
    )
    rejected = ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/reject",
            json={"reason": "Placeholder reason"},
            headers={**TECH, **match(reco["version"])},
        )
    )
    assert (
        rejected["review_status"] == "rejected" and rejected["review_note"] == "Placeholder reason"
    )
    assert ok(client.get(f"{API}/agronomy/cases/{case['id']}", headers=TECH))["status"] == "open"
    # outcome only after approval
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/outcome",
            json={"outcome": "unknown"},
            headers={**AGRO, **match(rejected["version"])},
        ),
        409,
        "NOT_APPROVED",
    )


def test_review_uses_if_match(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    edited = ok(
        client.patch(
            f"{API}/agronomy/recommendations/{reco['id']}",
            json={"recommendation_text": "Edited placeholder"},
            headers={**AGRO, **match(reco["version"])},
        )
    )
    # the reviewer read the old version, so approval is refused until they re-read
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**TECH, **match(reco["version"])},
        ),
        412,
    )
    ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**TECH, **match(edited["version"])},
        )
    )


def test_only_author_edits_and_only_while_pending(
    client: TestClient, world: dict[str, Any]
) -> None:
    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    error(
        client.patch(
            f"{API}/agronomy/recommendations/{reco['id']}",
            json={"safety_notes": "x"},
            headers={**AGRO2, **match(reco["version"])},
        ),
        409,
        "NOT_AUTHOR",
    )
    approved = ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**TECH, **match(reco["version"])},
        )
    )
    error(
        client.patch(
            f"{API}/agronomy/recommendations/{reco['id']}",
            json={"safety_notes": "x"},
            headers={**AGRO, **match(approved["version"])},
        ),
        409,
        "INVALID_STATUS",
    )


def test_follow_up_queue_and_outcome(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    due = date.today() + timedelta(days=3)
    reco = new_reco(client, case["id"], follow_up_date=due.isoformat())
    queue = ok(
        client.get(
            f"{API}/agronomy/recommendations",
            headers=TECH,
            params={"review_status": "pending_review"},
        )
    )
    assert [r["id"] for r in queue["items"]] == [reco["id"]]
    # not in the follow-up list until approved
    params = {"follow_up_by": (due + timedelta(days=1)).isoformat()}
    assert (
        ok(client.get(f"{API}/agronomy/recommendations", headers=AGRO, params=params))["items"]
        == []
    )
    approved = ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/approve",
            headers={**TECH, **match(reco["version"])},
        )
    )
    assert (
        len(ok(client.get(f"{API}/agronomy/recommendations", headers=AGRO, params=params))["items"])
        == 1
    )
    error(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/outcome",
            json={"outcome": "unknown"},
            headers={**TECH, **match(approved["version"])},
        ),
        403,
    )
    done = ok(
        client.post(
            f"{API}/agronomy/recommendations/{reco['id']}/outcome",
            json={"outcome": "partly_effective", "notes": "Placeholder outcome"},
            headers={**AGRO, **match(approved["version"])},
        )
    )
    assert (
        done["outcome"] == "partly_effective"
        and done["outcome_recorded_by"]["employee_code"] == "AGRO"
    )
    assert (
        ok(client.get(f"{API}/agronomy/recommendations", headers=AGRO, params=params))["items"]
        == []
    )


def test_idempotent_recommendation_create(client: TestClient, world: dict[str, Any]) -> None:
    case = new_case(client, world)
    headers = {**AGRO, "Idempotency-Key": idem_key()}
    body = {"recommendation_text": PLACEHOLDER}
    first = client.post(
        f"{API}/agronomy/cases/{case['id']}/recommendations", json=body, headers=headers
    )
    second = client.post(
        f"{API}/agronomy/cases/{case['id']}/recommendations", json=body, headers=headers
    )
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    detail = ok(client.get(f"{API}/agronomy/cases/{case['id']}", headers=AGRO))
    assert detail["recommendation_count"] == 1


def test_database_blocks_self_review(
    engine: Any, client: TestClient, world: dict[str, Any]
) -> None:
    import sqlalchemy as sa
    from sqlalchemy.exc import IntegrityError

    case = new_case(client, world)
    reco = new_reco(client, case["id"])
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE agronomy.case_recommendations SET review_status='approved', "
                "reviewed_by = recommended_by, reviewed_at = now() WHERE id = :id"
            ),
            {"id": reco["id"]},
        )
