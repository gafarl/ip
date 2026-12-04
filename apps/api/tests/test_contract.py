"""Contract tests against the supplied OpenAPI v1.0 (docs/specs/).

Operations taken from the supplied spec are validated against the spec's own
schemas. Endpoints the spec lacks are proposed additions documented in
docs/api/openapi-changes.md. Path parameter names are compared positionally
(the spec says {leadId}, the code says {lead_id}).
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from conftest import REPO_ROOT, Seeder, as_employee

SPEC_PATH = REPO_ROOT / "docs" / "specs" / "GBO_IP_API_Specification_v1.0.yaml"
IMPLEMENTED_FROM_SPEC = {
    ("get", "/facilities"),
    ("get", "/inventory/availability"),
    ("get", "/batches"),
    ("get", "/dispatches"),
    ("post", "/dispatches"),
    ("get", "/dispatches/{}"),
    ("get", "/health"),
    ("get", "/ready"),
    ("get", "/admin/audit-events"),
    # Phase 2 - CRM
    ("get", "/organisations"),
    ("post", "/organisations"),
    ("get", "/organisations/{}"),
    ("patch", "/organisations/{}"),
    ("get", "/organisations/{}/contacts"),
    ("post", "/organisations/{}/contacts"),
    ("get", "/leads"),
    ("post", "/leads"),
    ("get", "/leads/{}"),
    ("patch", "/leads/{}"),
    ("get", "/leads/{}/activities"),
    ("post", "/leads/{}/activities"),
    ("post", "/leads/{}/convert"),
    # Phase 3 - products and sales
    ("get", "/products"),
    ("post", "/products"),
    ("get", "/products/{}"),
    ("patch", "/products/{}"),
    ("get", "/quotations"),
    ("post", "/quotations"),
    ("post", "/quotations/{}/submit"),
    ("post", "/quotations/{}/convert-to-order"),
    ("get", "/sales-orders"),
    ("post", "/sales-orders"),
    ("get", "/sales-orders/{}"),
    ("patch", "/sales-orders/{}"),
    ("post", "/sales-orders/{}/confirm"),
    # Phase 4b - shipments, delivery confirmation, POD and claims
    ("post", "/dispatches/{}/shipments"),
    ("get", "/shipments/{}"),
    ("post", "/shipments/{}/tracking-events"),
    ("post", "/shipments/{}/issues"),
    ("post", "/shipments/{}/notify-customer"),
    ("post", "/shipments/{}/delivery-confirmation"),
    ("get", "/public/delivery-confirmations/{}"),
    ("post", "/public/delivery-confirmations/{}/submit"),
    ("post", "/shipments/{}/pod"),
    ("post", "/shipments/{}/claims"),
    ("post", "/files/upload-intents"),
    # Phase 6a
    ("get", "/manufacturing/production-orders"),
    ("post", "/manufacturing/production-orders"),
    ("post", "/manufacturing/production-orders/{}/complete"),
    # Phase 7
    ("get", "/intelligence/dashboard"),
    # Phase 6b
    ("get", "/agronomy/farms"),
    ("post", "/agronomy/farms"),
    ("get", "/agronomy/cases"),
    ("post", "/agronomy/cases"),
    ("post", "/agronomy/cases/{}/recommendations"),
    # Phase 5
    ("get", "/tally/sync-runs"),
    ("post", "/tally/sync-runs"),
    ("post", "/tally/connector/heartbeat"),
    ("get", "/tally/connector/jobs/next"),
    ("post", "/tally/connector/jobs/{}/result"),
}
PROPOSED_ADDITIONS = {
    # Phase 6a
    ("get", "/manufacturing/boms"),
    ("post", "/manufacturing/boms"),
    ("get", "/manufacturing/boms/{}"),
    ("patch", "/manufacturing/boms/{}"),
    ("post", "/manufacturing/boms/{}/approve"),
    ("post", "/manufacturing/boms/{}/retire"),
    ("get", "/manufacturing/production-orders/{}"),
    ("post", "/manufacturing/production-orders/{}/release"),
    ("post", "/manufacturing/production-orders/{}/cancel"),
    ("post", "/manufacturing/production-orders/{}/issue-materials"),
    ("get", "/batches/{}/qc-tests"),
    ("post", "/batches/{}/qc-tests"),
    ("get", "/batches/{}/genealogy"),
    # Phase 6b
    ("get", "/agronomy/farms/{}"),
    ("patch", "/agronomy/farms/{}"),
    ("get", "/agronomy/cases/{}"),
    ("patch", "/agronomy/cases/{}"),
    ("get", "/agronomy/recommendations"),
    ("get", "/agronomy/recommendations/{}"),
    ("patch", "/agronomy/recommendations/{}"),
    ("post", "/agronomy/recommendations/{}/approve"),
    ("post", "/agronomy/recommendations/{}/reject"),
    ("post", "/agronomy/recommendations/{}/outcome"),
    # Phase 7
    ("get", "/reports"),
    ("get", "/reports/{}/export.csv"),
    # Phase 5
    ("post", "/tally/connector/jobs/{}/batches"),
    ("get", "/tally/connectors"),
    ("post", "/tally/connectors"),
    ("post", "/tally/connectors/{}/rotate-credential"),
    ("post", "/tally/connectors/{}/revoke"),
    ("get", "/tally/companies"),
    ("post", "/tally/companies"),
    ("patch", "/tally/companies/{}"),
    ("get", "/tally/sync-runs/{}"),
    ("post", "/tally/sync-runs/{}/cancel"),
    ("get", "/tally/sync-errors"),
    ("post", "/tally/sync-errors/{}/resolve"),
    ("get", "/tally/ledger-maps"),
    ("post", "/tally/ledger-maps/{}/confirm"),
    ("post", "/tally/ledger-maps/{}/unmap"),
    ("get", "/tally/invoices"),
    ("get", "/tally/receipts"),
    ("get", "/tally/credit-notes"),
    ("get", "/tally/outstanding"),
    ("get", "/tally/reconciliation/dispatch-invoices"),
    # Phase 4b
    ("get", "/shipments"),
    ("patch", "/shipments/{}"),
    ("post", "/shipments/{}/cancel"),
    ("post", "/shipments/{}/close"),
    ("get", "/shipments/{}/issues"),
    ("patch", "/logistics-issues/{}"),
    ("post", "/shipments/{}/delivery-confirmation/revoke"),
    ("get", "/shipments/{}/delivery-confirmations"),
    ("post", "/shipments/{}/delivery-confirmations"),
    ("get", "/shipments/{}/notifications"),
    ("get", "/shipments/{}/pod"),
    ("post", "/pod/{}/verify"),
    ("post", "/pod/{}/reject"),
    ("get", "/claims"),
    ("get", "/claims/{}"),
    ("get", "/claims/{}/status-history"),
    ("post", "/claims/{}/evidence"),
    ("post", "/claims/{}/review"),
    ("post", "/claims/{}/decide"),
    ("post", "/claims/{}/settle"),
    ("post", "/claims/{}/close"),
    ("put", "/files/{}/content"),
    ("get", "/files/{}/content"),
    ("post", "/facilities"),
    ("patch", "/facilities/{}"),
    ("post", "/batches"),
    ("get", "/batches/{}"),
    ("post", "/batches/{}/quality"),
    ("get", "/inventory/stock"),
    ("get", "/inventory/movements"),
    ("post", "/inventory/receipts"),
    ("post", "/inventory/transfers"),
    ("get", "/inventory/adjustments"),
    ("post", "/inventory/adjustments"),
    ("get", "/inventory/adjustments/{}"),
    ("post", "/inventory/adjustments/{}/decide"),
    ("post", "/inventory/adjustments/{}/cancel"),
    ("patch", "/dispatches/{}"),
    ("post", "/dispatches/{}/status"),
    ("post", "/dispatches/{}/cancel"),
    ("get", "/dispatches/{}/status-history"),
    ("get", "/sales-orders/{}/fulfilment"),
    ("get", "/dispatch-queue"),
    ("get", "/me"),
    ("get", "/admin/roles"),
    ("get", "/admin/employees"),
    ("post", "/admin/employees"),
    ("get", "/admin/employees/{}"),
    ("patch", "/admin/employees/{}"),
    ("post", "/admin/employees/{}/role-assignments"),
    ("delete", "/admin/employees/{}/role-assignments/{}"),
    ("get", "/admin/scope-targets"),
    # Phase 2 - CRM
    ("get", "/lead-sources"),
    ("get", "/territories"),
    ("post", "/territories"),
    ("get", "/lead-assignees"),
    ("get", "/organisations/{}/360"),
    ("get", "/organisations/{}/addresses"),
    ("post", "/organisations/{}/addresses"),
    ("patch", "/contacts/{}"),
    ("post", "/leads/{}/duplicate-matches/{}/resolve"),
    ("post", "/leads/{}/duplicate-check"),
    # Phase 3 - products and sales
    ("get", "/product-categories"),
    ("post", "/product-categories"),
    ("post", "/products/{}/variants"),
    ("patch", "/product-variants/{}"),
    ("get", "/price-lists"),
    ("post", "/price-lists"),
    ("get", "/price-lists/{}"),
    ("patch", "/price-lists/{}"),
    ("put", "/price-lists/{}/items/{}"),
    ("delete", "/price-lists/{}/items/{}"),
    ("get", "/sellable-variants"),
    ("get", "/quotations/{}"),
    ("patch", "/quotations/{}"),
    ("post", "/quotations/{}/send"),
    ("post", "/quotations/{}/accept"),
    ("post", "/quotations/{}/reject"),
    ("post", "/quotations/{}/revise"),
    ("get", "/quotations/{}/revisions"),
    ("post", "/sales-orders/{}/hold"),
    ("post", "/sales-orders/{}/release"),
    ("post", "/sales-orders/{}/cancel"),
    ("post", "/sales-orders/{}/amend"),
    ("get", "/sales-orders/{}/status-history"),
    ("get", "/approval-requests"),
    ("get", "/approval-requests/{}"),
    ("post", "/approval-requests/{}/decide"),
    ("get", "/approval-policy"),
    ("patch", "/approval-policy"),
}


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    return yaml.safe_load(Path(SPEC_PATH).read_text())


def validator(spec: dict[str, Any], schema_name: str) -> Draft202012Validator:
    root = {"components": spec["components"], "$ref": f"#/components/schemas/{schema_name}"}
    return Draft202012Validator(root)


def operations(paths: dict[str, Any]) -> set[tuple[str, str]]:
    methods = {"get", "post", "put", "patch", "delete"}
    return {
        (m, re.sub(r"\{[^}]+\}", "{}", p))
        for p, item in paths.items()
        for m in item
        if m in methods
    }


def test_route_inventory(client: TestClient, spec: dict[str, Any]) -> None:
    implemented = {
        (m, p.removeprefix("/api/v1"))
        for m, p in operations(client.get("/api/v1/openapi.json").json()["paths"])
    }
    assert operations(spec["paths"]) >= IMPLEMENTED_FROM_SPEC
    assert implemented == IMPLEMENTED_FROM_SPEC | PROPOSED_ADDITIONS
    # Nothing outside the agreed set slips in undocumented.
    assert not PROPOSED_ADDITIONS & operations(spec["paths"])


def test_health_matches_spec(client: TestClient, spec: dict[str, Any]) -> None:
    for path in ("/api/v1/health", "/api/v1/ready"):
        validator(spec, "Health").validate(client.get(path).json())


def test_error_matches_spec(client: TestClient, spec: dict[str, Any]) -> None:
    validator(spec, "Error").validate(client.get("/api/v1/me").json())
    validator(spec, "ValidationError").validate(
        client.get("/api/v1/admin/audit-events", params={"page": 0}).json()
    )


def test_audit_page_matches_spec(client: TestClient, seed: Seeder, spec: dict[str, Any]) -> None:
    seed.employee("ADMIN", roles=("super_admin",))
    client.post(
        "/api/v1/admin/employees",
        json={"full_name": "Contract Test"},
        headers={**as_employee("ADMIN"), "Idempotency-Key": uuid.uuid4().hex},
    )
    body = client.get("/api/v1/admin/audit-events", headers=as_employee("ADMIN")).json()
    assert body["items"]
    validator(spec, "AuditEventPage").validate(body)


def test_crm_responses_match_spec(client: TestClient, seed: Seeder, spec: dict[str, Any]) -> None:
    seed.employee("MGR", roles=("sales_manager",))
    mgr = as_employee("MGR")

    def post(path: str, body: dict[str, Any]) -> Any:
        response = client.post(
            f"/api/v1{path}", json=body, headers={**mgr, "Idempotency-Key": uuid.uuid4().hex}
        )
        assert response.status_code in (200, 201), response.text
        return response.json()

    org = post("/organisations", {"name": "Contract Test Co", "organisation_type": "dealer"})
    validator(spec, "Organisation").validate(org)
    validator(spec, "OrganisationPage").validate(
        client.get("/api/v1/organisations", headers=mgr).json()
    )
    validator(spec, "Contact").validate(
        post(f"/organisations/{org['id']}/contacts", {"name": "Contract Contact"})
    )
    validator(spec, "ContactList").validate(
        client.get(f"/api/v1/organisations/{org['id']}/contacts", headers=mgr).json()
    )
    captured = post("/leads", {"name": "Contract Lead", "phone": "9000000999", "source": "manual"})
    validator(spec, "LeadCaptureResult").validate(captured)
    lead_id = captured["lead"]["id"]
    validator(spec, "Lead").validate(client.get(f"/api/v1/leads/{lead_id}", headers=mgr).json())
    validator(spec, "LeadPage").validate(client.get("/api/v1/leads", headers=mgr).json())
    activity = post(
        f"/leads/{lead_id}/activities",
        {"activity_type": "call", "occurred_at": datetime.now(UTC).isoformat()},
    )
    validator(spec, "Activity").validate(activity)
    validator(spec, "ActivityList").validate(
        client.get(f"/api/v1/leads/{lead_id}/activities", headers=mgr).json()
    )
    client.patch(f"/api/v1/leads/{lead_id}", json={"status": "qualified"}, headers=mgr)
    result = post(f"/leads/{lead_id}/convert", {"existing_organisation_id": org["id"]})
    validator(spec, "LeadConvertResult").validate(result)


def test_sales_responses_match_spec(client: TestClient, seed: Seeder, spec: dict[str, Any]) -> None:
    seed.employee("ADMIN", roles=("super_admin",))
    seed.employee("MGR", roles=("sales_manager",))
    admin, mgr = as_employee("ADMIN"), as_employee("MGR")

    def post(path: str, body: Any, who: dict[str, str]) -> Any:
        response = client.post(
            f"/api/v1{path}", json=body, headers={**who, "Idempotency-Key": uuid.uuid4().hex}
        )
        assert response.status_code in (200, 201), response.text
        return response.json()

    product = post(
        "/products", {"sku": "CT-1", "name": "Contract product", "base_unit": "kg"}, admin
    )
    validator(spec, "Product").validate(product)
    variant = post(
        f"/products/{product['id']}/variants",
        {"sku": "CT-1-5", "name": "5 kg", "sales_unit": "bag"},
        admin,
    )
    validator(spec, "Product").validate(
        client.get(f"/api/v1/products/{product['id']}", headers=mgr).json()
    )
    validator(spec, "ProductPage").validate(client.get("/api/v1/products", headers=mgr).json())
    org = post("/organisations", {"name": "Contract Sales Co", "organisation_type": "dealer"}, mgr)
    items = [
        {
            "variant_id": variant["id"],
            "quantity": {"value": "2", "unit": "bag"},
            "unit_price": {"amount": "10.50", "currency": "INR"},
        }
    ]
    quotation = post("/quotations", {"organisation_id": org["id"], "items": items}, mgr)
    validator(spec, "Quotation").validate(quotation)
    validator(spec, "QuotationPage").validate(client.get("/api/v1/quotations", headers=mgr).json())
    order = post("/sales-orders", {"organisation_id": org["id"], "items": items}, mgr)
    validator(spec, "SalesOrder").validate(order)
    validator(spec, "SalesOrder").validate(
        client.get(f"/api/v1/sales-orders/{order['id']}", headers=mgr).json()
    )
    validator(spec, "SalesOrderPage").validate(
        client.get("/api/v1/sales-orders", headers=mgr).json()
    )
