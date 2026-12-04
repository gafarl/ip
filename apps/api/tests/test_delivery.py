"""Shipments, customer confirmation links, POD and claims (phase 4b, ADR 0008).

Fictional test data only: customers, phone numbers, transporters and amounts are made up.
"""

from __future__ import annotations

import re
import uuid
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
    WH2,
    advance,
    confirmed_order,
    dispatch_body,
    get,
    make_batch,
    ok,
    post,
    receive,
    world,
)

from conftest import Seeder, as_employee, idem_key
from gbo_api.config import Settings
from gbo_api.modules.logistics import delivery
from gbo_api.shared.ratelimit import RateLimiter
from gbo_worker import jobs

FIN = as_employee("FIN")
SALES = as_employee("SALES")
PDF = b"%PDF-1.4\n% fictional test proof of delivery\n%%EOF\n"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def act(
    client: TestClient, path: str, body: Any, who: dict[str, str], version: int | None = None
) -> Any:
    headers = {**who, "Idempotency-Key": idem_key()}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.post(f"{API}{path}", json=body, headers=headers)


@pytest.fixture
def shipped(client: TestClient, world: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    """A dispatched order of 5 bottles (batch-tracked) and 2 bags, not yet shipped."""
    batch = make_batch(client, world, f"TB-S{uuid.uuid4().hex[:4]}")
    ok(receive(client, world["main"], world["bottle"], "10", batch), 201)
    ok(receive(client, world["main"], world["bag"], "4"), 201)
    order = confirmed_order(client, [(world["bottle"], "5"), (world["bag"], "2")])
    d = ok(
        post(
            client,
            "/dispatches",
            dispatch_body(order, world["main"], [(0, "5", batch), (1, "2", None)]),
            LOG,
        ),
        201,
    )
    return {"order": order, "dispatch": d, "world": world}


def ship_it(client: TestClient, dispatch_id: str, **extra: Any) -> Any:
    body = {
        "transporter_name": "Test Roadways",
        "tracking_mode": "manual",
        "lr_number": "LR-T-1",
        **extra,
    }
    return post(client, f"/dispatches/{dispatch_id}/shipments", body, LOG)


def opted_in_contact(client: TestClient, org_id: str) -> dict[str, Any]:
    return ok(
        post(
            client,
            f"/organisations/{org_id}/contacts",
            {
                "name": "Test Receiver",
                "whatsapp": "+91 90000 00001",
                "whatsapp_opt_in": True,
                "whatsapp_opt_in_source": "Verbal consent on call (test)",
            },
            MGR,
        ),
        201,
    )


def relay(settings: Settings, engine: sa.Engine) -> dict[str, Any]:
    factory = sessionmaker(engine, expire_on_commit=False)
    return jobs.relay_outbox(factory, {delivery.TOPIC: delivery.outbox_handler(lambda: settings)})


def upload(
    client: TestClient,
    shipment_id: str,
    data: bytes,
    who: dict[str, str] = LOG,
    *,
    purpose: str = "pod",
    content_type: str = "application/pdf",
) -> tuple[str, Any]:
    intent = ok(
        client.post(
            f"{API}/files/upload-intents",
            json={
                "file_name": "../pod scan.pdf",
                "content_type": content_type,
                "size_bytes": len(data),
                "purpose": purpose,
                "related_entity_type": "shipment",
                "related_entity_id": shipment_id,
            },
            headers=who,
        ),
        201,
    )
    url = intent["upload_url"].replace("http://testserver", "")
    return intent["file_id"], client.put(url, content=data, headers={"Content-Type": content_type})


# --- shipments and tracking ------------------------------------------------------------------
def test_shipment_follows_the_dispatch(client: TestClient, shipped: dict[str, Any]) -> None:
    d = shipped["dispatch"]
    early = ship_it(client, d["id"])
    assert early.status_code == 409 and early.json()["code"] == "DISPATCH_NOT_DISPATCHED"
    d = ok(advance(client, d, "dispatched"))

    assert ship_it(client, d["id"], tracking_mode="carrier_api").status_code == 422
    s = ok(ship_it(client, d["id"], vehicle_number="TS 01 AB 0001"), 201)
    assert s["shipment_number"].startswith("SH/") and s["status"] == "dispatched"
    assert (s["confirmation_status"], s["pod_status"]) == ("not_requested", "missing")
    assert [(i["line_no"], i["dispatched"]["value"]) for i in s["items"]] == [(1, "5"), (2, "2")]
    again = ship_it(client, d["id"])
    assert again.status_code == 409 and again.json()["code"] == "SHIPMENT_EXISTS"
    assert get(client, f"/dispatches/{d['id']}", LOG)["shipment_number"] == s["shipment_number"]

    # Status follows the latest event by time, so a back-dated entry fits in.
    ok(
        act(
            client,
            f"/shipments/{s['id']}/tracking-events",
            {"event_type": "delivered", "event_time": "2030-01-01T00:00:00Z", "source": "manual"},
            LOG,
        ),
        422,
    )
    ok(
        act(
            client,
            f"/shipments/{s['id']}/tracking-events",
            {"event_type": "in_transit", "event_time": s["dispatched_at"], "location_text": "Hub"},
            LOG,
        ),
        201,
    )
    s = get(client, f"/shipments/{s['id']}", LOG)
    assert s["status"] == "in_transit" and len(s["tracking_events"]) == 1
    # The idempotency key is optional for tracking events, issues and POD registration.
    no_key = client.post(
        f"{API}/shipments/{s['id']}/tracking-events",
        json={"event_type": "reached_hub", "event_time": s["dispatched_at"]},
        headers=LOG,
    )
    assert no_key.status_code == 201

    # Another facility's operator cannot see it; a sales executive (read) can.
    assert client.get(f"{API}/shipments/{s['id']}", headers=WH2).status_code == 404
    assert get(client, "/shipments", LOG, attention=["overdue"])["items"] == []


def test_cancel_only_mistakes(client: TestClient, shipped: dict[str, Any]) -> None:
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    ok(
        act(
            client,
            f"/shipments/{s['id']}/tracking-events",
            {"event_type": "picked_up", "event_time": s["dispatched_at"]},
            LOG,
        ),
        201,
    )
    s = get(client, f"/shipments/{s['id']}", LOG)
    used = act(client, f"/shipments/{s['id']}/cancel", {"reason": "test"}, LOG, s["version"])
    assert used.status_code == 409 and used.json()["code"] == "SHIPMENT_IN_USE"


# --- WhatsApp and the confirmation link --------------------------------------------------------
def test_confirmation_link_end_to_end(
    client: TestClient, shipped: dict[str, Any], settings: Settings, engine: sa.Engine, seed: Seeder
) -> None:
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    org = shipped["order"]["organisation_id"]

    none = act(client, f"/shipments/{s['id']}/notify-customer", {"channels": ["whatsapp"]}, LOG)
    assert none.status_code == 409 and none.json()["code"] == "NO_WHATSAPP_CONTACT"
    plain = ok(
        post(
            client,
            f"/organisations/{org}/contacts",
            {"name": "Test No Consent", "whatsapp": "+91 90000 00002", "is_primary": True},
            MGR,
        ),
        201,
    )
    refused = act(client, f"/shipments/{s['id']}/notify-customer", {"channels": ["whatsapp"]}, LOG)
    assert refused.json()["code"] == "WHATSAPP_NOT_OPTED_IN"
    contact = opted_in_contact(client, org)
    assert contact["whatsapp_opt_in"] is True and plain["whatsapp_opt_in"] is False

    body = {"channels": ["whatsapp"], "recipient_contact_id": contact["id"]}
    accepted = ok(act(client, f"/shipments/{s['id']}/notify-customer", body, LOG), 202)
    assert accepted["status"] == "queued"

    hindi = act(
        client,
        f"/shipments/{s['id']}/delivery-confirmation",
        {**body, "expires_in_hours": 72, "language": "hi"},
        LOG,
    )
    assert hindi.status_code == 422 and hindi.json()["code"] == "TEMPLATE_LANGUAGE_UNAVAILABLE"
    otp = act(
        client,
        f"/shipments/{s['id']}/delivery-confirmation",
        {**body, "expires_in_hours": 72, "require_otp": True},
        LOG,
    )
    assert otp.json()["code"] == "OTP_NOT_AVAILABLE"
    first = ok(
        act(
            client,
            f"/shipments/{s['id']}/delivery-confirmation",
            {**body, "expires_in_hours": 72},
            LOG,
        ),
        202,
    )
    second = ok(
        act(
            client,
            f"/shipments/{s['id']}/delivery-confirmation",
            {**body, "expires_in_hours": 24},
            LOG,
        ),
        202,
    )
    token = second["preview_url"].rsplit("/", 1)[1]
    old_token = first["preview_url"].rsplit("/", 1)[1]
    assert len(token) >= 43

    # The raw token is nowhere in the database: not the token table, outbox or notifications.
    with engine.connect() as conn:
        dump = " ".join(
            str(row)
            for table in (
                "logistics.customer_confirmation_tokens",
                "core.outbox_messages",
                "logistics.notification_events",
                "security.audit_log",
                "core.idempotency_keys",
            )
            for row in conn.execute(sa.text(f"SELECT * FROM {table}"))
        )
    assert token not in dump and old_token not in dump

    # The worker sends: replaced links fail instead of going out; the live one is sent.
    result = relay(settings, engine)
    assert result["sent"] == 3
    sent = get(client, f"/shipments/{s['id']}/notifications", LOG)["items"]
    assert sorted(n["send_status"] for n in sent) == ["failed", "sent", "sent"]
    assert all(n["recipient"] == "•••0001" for n in sent)
    assert relay(settings, engine)["claimed"] == 0

    # Public page: only what is needed, no internal ids; the old link is dead.
    assert client.get(f"{API}/public/delivery-confirmations/{old_token}").status_code == 404
    assert client.get(f"{API}/public/delivery-confirmations/{'x' * 43}").status_code == 404
    view = client.get(f"{API}/public/delivery-confirmations/{token}")
    assert view.status_code == 200 and view.headers["Cache-Control"] == "no-store"
    assert not UUID_RE.search(view.text)
    page = view.json()
    assert [(i["line_ref"], i["dispatched_quantity"]["value"]) for i in page["items"]] == [
        (1, "5"),
        (2, "2"),
    ]
    assert shipped["order"]["order_number"] not in view.text

    submit = f"{API}/public/delivery-confirmations/{token}/submit"
    base = {"confirmer_name": "Test Receiver", "acknowledgement": True}
    wrong = client.post(
        submit,
        json={
            **base,
            "receipt_status": "received_complete",
            "items": [{"line_ref": 1, "received_quantity": {"value": "4"}}],
        },
    )
    assert wrong.status_code == 422
    too_many = client.post(
        submit,
        json={
            **base,
            "receipt_status": "received_with_discrepancy",
            "items": [{"line_ref": 1, "received_quantity": {"value": "6"}}],
        },
    )
    assert too_many.status_code == 422
    done = client.post(
        submit,
        json={
            **base,
            "receipt_status": "received_with_discrepancy",
            "condition": "damaged",
            "items": [
                {
                    "line_ref": 1,
                    "received_quantity": {"value": "4"},
                    "damaged_quantity": {"value": "1"},
                    "discrepancy_reason": "One bottle missing, one leaking",
                }
            ],
        },
    )
    assert done.status_code == 201, done.text
    assert not UUID_RE.search(done.text)
    assert client.post(submit, json={**base, "receipt_status": "not_received"}).status_code == 404

    s = get(client, f"/shipments/{s['id']}", LOG)
    assert (s["status"], s["confirmation_status"]) == ("delivered", "discrepancy")
    assert s["confirmation_link"]["status"] == "used"
    line = s["items"][0]
    assert (
        line["customer_received"]["value"],
        line["damaged"]["value"],
        line["short"]["value"],
    ) == ("4", "1", "1")
    assert {"discrepancy", "pod_missing"} <= set(s["attention"])
    again = act(
        client, f"/shipments/{s['id']}/delivery-confirmation", {**body, "expires_in_hours": 72}, LOG
    )
    assert again.json()["code"] == "ALREADY_CONFIRMED"
    confirmations = get(client, f"/shipments/{s['id']}/delivery-confirmations", LOG)["items"]
    assert confirmations[0]["verification_method"] == "secure_token"
    assert (
        seed.scalar(
            "SELECT count(*) FROM security.audit_log WHERE table_name = 'shipments' AND actor_type = 'system'"
        )
        == 1
    )


def test_public_endpoints_are_rate_limited(client: TestClient, settings: Settings) -> None:
    client.app.state.public_limiter = RateLimiter(3, 600)  # type: ignore[attr-defined]
    codes = [
        client.get(f"{API}/public/delivery-confirmations/{'y' * 43}").status_code for _ in range(4)
    ]
    assert codes == [404, 404, 404, 429]


def test_staff_recorded_confirmation(client: TestClient, shipped: dict[str, Any]) -> None:
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    c = ok(
        act(
            client,
            f"/shipments/{s['id']}/delivery-confirmations",
            {"confirmer_name": "Test Store Keeper", "receipt_status": "received_complete"},
            LOG,
        ),
        201,
    )
    assert c["verification_method"] == "staff_recorded" and c["recorded_by"]["full_name"]
    s = get(client, f"/shipments/{s['id']}", LOG)
    assert (s["status"], s["confirmation_status"]) == ("delivered", "confirmed")


# --- POD, claims and closing -------------------------------------------------------------------
def test_pod_claim_and_close(client: TestClient, shipped: dict[str, Any], seed: Seeder) -> None:
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    sid = s["id"]
    ok(
        act(
            client,
            f"/shipments/{sid}/delivery-confirmations",
            {
                "confirmer_name": "Test Store Keeper",
                "receipt_status": "received_with_discrepancy",
                "items": [{"line_ref": 2, "received_quantity": {"value": "1"}}],
            },
            LOG,
        ),
        201,
    )

    # Upload: signature, type sniffing and size are checked.
    file_id, response = upload(client, sid, PDF)
    bad = client.put(
        f"{API}/files/{file_id}/content?expires=9999999999&signature=nope",
        content=PDF,
        headers={"Content-Type": "application/pdf"},
    )
    assert bad.status_code == 403
    assert response.status_code == 204
    fake_id, fake = upload(client, sid, b"MZ" + b"\0" * 40)
    assert fake.status_code == 415
    big = client.post(
        f"{API}/files/upload-intents",
        json={
            "file_name": "x.pdf",
            "content_type": "application/pdf",
            "size_bytes": 50_000_000,
            "purpose": "pod",
            "related_entity_type": "shipment",
            "related_entity_id": sid,
        },
        headers=LOG,
    )
    assert big.status_code == 422
    exe = client.post(
        f"{API}/files/upload-intents",
        json={
            "file_name": "x.exe",
            "content_type": "application/x-msdownload",
            "size_bytes": 10,
            "purpose": "pod",
            "related_entity_type": "shipment",
            "related_entity_id": sid,
        },
        headers=LOG,
    )
    assert exe.status_code == 422

    pod = ok(
        act(
            client,
            f"/shipments/{sid}/pod",
            {"file_id": file_id, "document_type": "signed_pod"},
            LOG,
        ),
        201,
    )
    assert pod["verification_status"] == "pending" and pod["file"]["file_name"] == "pod scan.pdf"
    assert (
        act(
            client, f"/shipments/{sid}/pod", {"file_id": fake_id, "document_type": "other"}, LOG
        ).status_code
        == 422
    )
    downloaded = client.get(f"{API}/files/{file_id}/content", headers=MGR)
    assert downloaded.content == PDF and downloaded.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get(f"{API}/files/{file_id}/content", headers=WH2).status_code == 404
    assert act(client, f"/pod/{pod['id']}/verify", None, LOG).status_code == 403  # no permission
    pod = ok(act(client, f"/pod/{pod['id']}/verify", None, MGR, pod["version"]))
    assert pod["verification_status"] == "verified"
    assert get(client, f"/shipments/{sid}", LOG)["pod_status"] == "verified"

    # Claim: raised by logistics, decided by someone else, settled with the Tally reference.
    claim = ok(
        act(
            client,
            f"/shipments/{sid}/claims",
            {
                "claim_type": "shortage",
                "description": "One bag short (test)",
                "claimed_amount": {"amount": "100", "currency": "INR"},
            },
            LOG,
        ),
        201,
    )
    assert claim["status"] == "open" and claim["claim_number"].startswith("CL/")
    s = get(client, f"/shipments/{sid}", LOG)
    blocked = act(client, f"/shipments/{sid}/close", {"note": "test"}, LOG, s["version"])
    assert blocked.status_code == 409 and blocked.json()["code"] == "SHIPMENT_NOT_CLOSABLE"
    assert (
        act(
            client,
            f"/claims/{claim['id']}/decide",
            {"decision": "approved", "resolution_type": "credit_note", "note": "ok"},
            LOG,
        ).status_code
        == 403
    )
    claim = ok(act(client, f"/claims/{claim['id']}/review", {}, FIN, claim["version"]))
    claim = ok(
        act(
            client,
            f"/claims/{claim['id']}/decide",
            {
                "decision": "approved",
                "resolution_type": "credit_note",
                "approved_amount": {"amount": "100"},
                "note": "Shortage confirmed",
            },
            FIN,
            claim["version"],
        )
    )
    early_close = act(
        client, f"/claims/{claim['id']}/close", {"reason": "x"}, FIN, claim["version"]
    )
    assert early_close.json()["code"] == "INVALID_STATUS"
    claim = ok(
        act(
            client,
            f"/claims/{claim['id']}/settle",
            {"settlement_reference": "TEST-CN-0001"},
            FIN,
            claim["version"],
        )
    )
    claim = ok(
        act(
            client,
            f"/claims/{claim['id']}/close",
            {"reason": "Credit note issued in Tally"},
            FIN,
            claim["version"],
        )
    )
    assert claim["status"] == "closed" and claim["approved_amount"]["amount"] == "100.00"
    steps = [
        h["new_status"] for h in get(client, f"/claims/{claim['id']}/status-history", LOG)["items"]
    ]
    assert steps == ["open", "under_review", "approved", "settled", "closed"]

    s = get(client, f"/shipments/{sid}", LOG)
    assert "ready_to_close" in s["attention"]
    no_note = act(client, f"/shipments/{sid}/close", {}, LOG, s["version"])
    assert no_note.status_code == 422
    s = ok(
        act(
            client,
            f"/shipments/{sid}/close",
            {"note": "Short bag settled by credit note"},
            LOG,
            s["version"],
        )
    )
    assert s["closed_at"] and s["attention"] == []
    assert get(client, "/shipments", LOG, state="closed")["meta"]["total"] == 1


def test_no_self_verification_or_self_decision(client: TestClient, shipped: dict[str, Any]) -> None:
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    file_id, response = upload(client, s["id"], PDF, ADMIN)
    assert response.status_code == 204
    pod = ok(
        act(
            client,
            f"/shipments/{s['id']}/pod",
            {"file_id": file_id, "document_type": "delivery_photo"},
            ADMIN,
        ),
        201,
    )
    own = act(client, f"/pod/{pod['id']}/verify", None, ADMIN)
    assert own.status_code == 403 and own.json()["code"] == "SELF_VERIFICATION"
    claim = ok(
        act(
            client,
            f"/shipments/{s['id']}/claims",
            {"claim_type": "damage", "description": "test"},
            ADMIN,
        ),
        201,
    )
    mine = act(
        client, f"/claims/{claim['id']}/decide", {"decision": "rejected", "note": "no"}, ADMIN
    )
    assert mine.status_code == 403 and mine.json()["code"] == "SELF_APPROVAL"


def test_opt_in_needs_a_number_and_resets_when_it_changes(
    client: TestClient, shipped: dict[str, Any]
) -> None:
    org = shipped["order"]["organisation_id"]
    none = post(
        client,
        f"/organisations/{org}/contacts",
        {"name": "Test No Number", "whatsapp_opt_in": True},
        MGR,
    )
    assert none.status_code == 422
    contact = opted_in_contact(client, org)
    changed = client.patch(
        f"{API}/contacts/{contact['id']}",
        json={"whatsapp": "+91 90000 00009"},
        headers={**MGR, "If-Match": f'"{contact["version"]}"'},
    )
    assert ok(changed)["whatsapp_opt_in"] is False


def test_responses_match_spec(
    client: TestClient, shipped: dict[str, Any], settings: Settings, engine: sa.Engine
) -> None:
    spec = yaml.safe_load(Path(SPEC_PATH).read_text())
    d = ok(advance(client, shipped["dispatch"], "dispatched"))
    s = ok(ship_it(client, d["id"]), 201)
    contact = opted_in_contact(client, shipped["order"]["organisation_id"])
    body = {"channels": ["whatsapp"], "recipient_contact_id": contact["id"]}
    event = ok(
        act(
            client,
            f"/shipments/{s['id']}/tracking-events",
            {"event_type": "picked_up", "event_time": s["dispatched_at"]},
            LOG,
        ),
        201,
    )
    issue = ok(
        act(
            client,
            f"/shipments/{s['id']}/issues",
            {"issue_type": "delay", "description": "Truck late (test)"},
            LOG,
        ),
        201,
    )
    note = ok(act(client, f"/shipments/{s['id']}/notify-customer", body, LOG), 202)
    link = ok(
        act(
            client,
            f"/shipments/{s['id']}/delivery-confirmation",
            {**body, "expires_in_hours": 72},
            LOG,
        ),
        202,
    )
    token = link["preview_url"].rsplit("/", 1)[1]
    view = ok(client.get(f"{API}/public/delivery-confirmations/{token}"))
    confirmation = ok(
        client.post(
            f"{API}/public/delivery-confirmations/{token}/submit",
            json={
                "confirmer_name": "Test",
                "receipt_status": "received_complete",
                "acknowledgement": True,
            },
        ),
        201,
    )
    intent = ok(
        client.post(
            f"{API}/files/upload-intents",
            json={
                "file_name": "p.pdf",
                "content_type": "application/pdf",
                "size_bytes": len(PDF),
                "purpose": "pod",
                "related_entity_type": "shipment",
                "related_entity_id": s["id"],
            },
            headers=LOG,
        ),
        201,
    )
    client.put(
        intent["upload_url"].replace("http://testserver", ""),
        content=PDF,
        headers={"Content-Type": "application/pdf"},
    )
    pod = ok(
        act(
            client,
            f"/shipments/{s['id']}/pod",
            {"file_id": intent["file_id"], "document_type": "signed_pod"},
            LOG,
        ),
        201,
    )
    claim = ok(
        act(
            client,
            f"/shipments/{s['id']}/claims",
            {"claim_type": "damage", "description": "test"},
            LOG,
        ),
        201,
    )
    checks = {
        "Shipment": get(client, f"/shipments/{s['id']}", LOG),
        "TrackingEvent": event,
        "LogisticsIssue": issue,
        "NotificationAccepted": note,
        "ConfirmationRequestResult": link,
        "PublicConfirmationView": view,
        "DeliveryConfirmation": confirmation,
        "UploadIntent": intent,
        "Pod": pod,
        "Claim": claim,
    }
    errors = {}
    for name, value in checks.items():
        found = [e.message for e in validator(spec, name).iter_errors(value)]
        if found:
            errors[name] = found[:5]
    assert not errors, errors
    assert relay(settings, engine)["sent"] == 2
