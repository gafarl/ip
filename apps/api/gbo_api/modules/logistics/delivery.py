"""Customer notifications and delivery confirmation (phase 4b, ADR 0008).

D10 default: the confirmation link reaches the customer by WhatsApp only; no OTP; it
expires after 72 hours unless staff choose another period (1 to 336 hours).
D11 default: WhatsApp goes through `whatsapp.provider_for`; development uses a log-only fake.

Rules (blueprint section 8):
- No message is queued unless the contact has a WhatsApp number and a recorded opt-in.
- Messages are queued in the transactional outbox and sent by the worker after commit.
- A link is 256-bit, single use, stored only as a hash, revoked when replaced, when the
  shipment is cancelled or closed, or by staff. Opening a link is not evidence; only a
  submitted confirmation is.
- The public page shows only the shipment number, dispatch date, transporter, LR number
  and line descriptions with quantities; lines are addressed by line_ref (1..n).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gbo_api.config import DeliverySettings
from gbo_api.modules.audit import service as audit
from gbo_api.modules.crm.models import Contact
from gbo_api.modules.identity.principal import Principal
from gbo_api.modules.inventory import stock
from gbo_api.modules.logistics import shipments as ship
from gbo_api.modules.logistics import whatsapp
from gbo_api.modules.logistics.delivery_schemas import (
    ConfirmationRequestCreate,
    ConfirmationRequestResult,
    DeliveryConfirmationOut,
    NotificationAccepted,
    NotificationOut,
    PublicConfirmationLine,
    PublicConfirmationSubmit,
    PublicConfirmationView,
    ShipmentNotificationRequest,
    StaffConfirmationCreate,
    _ConfirmationBase,
)
from gbo_api.modules.logistics.models import (
    ConfirmationToken,
    DeliveryConfirmation,
    DeliveryConfirmationItem,
    Dispatch,
    NotificationEvent,
    Shipment,
    ShipmentItem,
)
from gbo_api.modules.sales import documents as docs
from gbo_api.modules.sales.models import SalesOrder
from gbo_api.shared import outbox, signing
from gbo_api.shared.concurrency import check_if_match
from gbo_api.shared.errors import ApiError, conflict, not_found
from gbo_api.shared.numbering import BUSINESS_TZ

logger = logging.getLogger("gbo.delivery")

NOTIFY = "logistics.customer.notify"
TOKEN_PURPOSE = "delivery-confirmation"  # noqa: S105 - an HMAC label, not a secret
TOPIC = "whatsapp.send"
ZERO = Decimal(0)


def token_for(settings: DeliverySettings, token_id: uuid.UUID) -> str:
    return signing.derive(settings.signing_secret, TOKEN_PURPOSE, str(token_id))


def link_for(settings: DeliverySettings, token_id: uuid.UUID) -> str:
    return f"{settings.public_web_url.rstrip('/')}/confirm/{token_for(settings, token_id)}"


# --- recipients -------------------------------------------------------------------------------
def _order_for(session: Session, s: Shipment) -> SalesOrder:
    d = session.get(Dispatch, s.dispatch_id)
    assert d is not None
    order = session.get(SalesOrder, d.sales_order_id)
    assert order is not None
    return order


def recipient(
    session: Session, organisation_id: uuid.UUID, contact_id: uuid.UUID | None
) -> Contact:
    """The chosen contact, or the customer's primary contact; must have opted in."""
    if contact_id is not None:
        contact = session.get(Contact, contact_id)
        if contact is None or contact.organisation_id != organisation_id or not contact.is_active:
            raise ship.validation_error(
                "Choose an active contact of this customer.", "recipient_contact_id"
            )
    else:
        contact = session.scalars(
            select(Contact)
            .where(
                Contact.organisation_id == organisation_id,
                Contact.is_active,
                Contact.whatsapp_phone.is_not(None),
            )
            .order_by(Contact.is_primary.desc(), Contact.whatsapp_opt_in_at.desc().nulls_last())
        ).first()
        if contact is None:
            raise conflict(
                "No contact of this customer has a WhatsApp number.", "NO_WHATSAPP_CONTACT"
            )
    if not contact.whatsapp_phone:
        raise conflict(f"{contact.full_name} has no WhatsApp number.", "NO_WHATSAPP_CONTACT")
    if contact.whatsapp_opt_in_at is None:
        raise conflict(
            f"{contact.full_name} has not agreed to receive WhatsApp messages. "
            "Record their opt-in on the customer's contact first.",
            "WHATSAPP_NOT_OPTED_IN",
            details={"contact_id": str(contact.id)},
        )
    return contact


def _check_request(channels: Sequence[str], language: str) -> None:
    if "whatsapp" not in channels:
        raise ship.validation_error(
            "Links are sent by WhatsApp only for now (decision D10).", "channels"
        )
    if language != "en":
        raise ApiError(
            422,
            "TEMPLATE_LANGUAGE_UNAVAILABLE",
            "Only the English message is drafted so far. Hindi and Gujarati wording "
            "must come from GBO.",
            details={"field": "language"},
        )


def _queue(
    session: Session,
    principal: Principal,
    s: Shipment,
    contact: Contact,
    *,
    template: str,
    language: str,
    params: dict[str, str],
    token: ConfirmationToken | None = None,
) -> NotificationEvent:
    n = NotificationEvent(
        shipment_id=s.id,
        contact_id=contact.id,
        channel="whatsapp",
        template_code=f"{template}_{language}",
        event_type=template,
        language=language,
        payload=params,
        confirmation_token_id=token.id if token else None,
        send_status="queued",
        created_by=principal.employee_id,
    )
    session.add(n)
    session.flush()
    outbox.enqueue(
        session,
        topic=TOPIC,
        payload={"notification_id": str(n.id)},
        aggregate_type="logistics.shipment",
        aggregate_id=s.id,
        dedupe_key=f"notification:{n.id}",
    )
    audit.record(
        session,
        entity="logistics.notification_events",
        action="insert",
        record_id=n.id,
        actor_employee_id=principal.employee_id,
        new={
            "shipment_id": s.id,
            "contact_id": contact.id,
            "template": n.template_code,
            "to": whatsapp.mask_phone(contact.whatsapp_phone or ""),
        },
    )
    return n


def _when(value: datetime | None) -> str:
    return value.astimezone(BUSINESS_TZ).strftime("%d %b %Y") if value else ""


# --- notify -----------------------------------------------------------------------------------
def notify_customer(
    session: Session,
    principal: Principal,
    settings: DeliverySettings,
    shipment_id: uuid.UUID,
    data: ShipmentNotificationRequest,
) -> NotificationAccepted:
    s = ship.get_shipment(session, principal, shipment_id, NOTIFY)
    ship.require_active(s, "send updates")
    if "secure_link" in data.channels:
        raise ship.validation_error(
            "Send the confirmation link with 'Request confirmation' instead.", "channels"
        )
    _check_request(data.channels, data.language)
    whatsapp.provider_for(settings)
    order = _order_for(session, s)
    contact = recipient(session, order.organisation_id, data.recipient_contact_id)
    eta = ""
    if data.include_tracking_summary and s.estimated_delivery_at:
        eta = f"Expected delivery {_when(s.estimated_delivery_at)}."
    params = {
        "order_ref": order.customer_po_number or order.order_number,
        "shipment_ref": s.shipment_number,
        "transporter": s.transporter_name or "",
        "lr": f", LR {s.lr_gr_number}" if s.lr_gr_number else "",
        "eta": eta,
    }
    n = _queue(
        session,
        principal,
        s,
        contact,
        template="dispatch_update",
        language=data.language,
        params=params,
    )
    return NotificationAccepted(notification_id=n.id, status="queued", channels=["whatsapp"])


# --- confirmation link ------------------------------------------------------------------------
def request_confirmation(
    session: Session,
    principal: Principal,
    settings: DeliverySettings,
    shipment_id: uuid.UUID,
    data: ConfirmationRequestCreate,
) -> ConfirmationRequestResult:
    s = ship.get_shipment(session, principal, shipment_id, NOTIFY, lock=True)
    ship.require_active(s, "send a confirmation link")
    if s.confirmation_status not in ("not_requested", "requested"):
        raise conflict("The delivery has already been confirmed.", "ALREADY_CONFIRMED")
    if data.require_otp:
        raise ApiError(
            422,
            "OTP_NOT_AVAILABLE",
            "One-time codes are not used for now (decision D10).",
            details={"field": "require_otp"},
        )
    _check_request(data.channels, data.language)
    whatsapp.provider_for(settings)
    order = _order_for(session, s)
    contact = recipient(session, order.organisation_id, data.recipient_contact_id)
    replaced = ship.revoke_live_tokens(session, s.id, "Replaced by a new link")
    now = datetime.now(UTC)
    token = ConfirmationToken(
        id=uuid.uuid4(),
        shipment_id=s.id,
        contact_id=contact.id,
        channel="whatsapp",
        language=data.language,
        expires_at=now + timedelta(hours=data.expires_in_hours),
        created_by=principal.employee_id,
        created_at=now,
    )
    token.token_hash = signing.token_hash(token_for(settings, token.id))
    session.add(token)
    session.flush()
    n = _queue(
        session,
        principal,
        s,
        contact,
        template="delivery_confirmation",
        language=data.language,
        params={"shipment_ref": s.shipment_number, "expires": _when(token.expires_at)},
        token=token,
    )
    old = s.confirmation_status
    s.confirmation_status = "requested"
    ship.audit_change(
        session,
        principal,
        s,
        "update",
        {"confirmation_link": "issued", "expires_at": token.expires_at, "replaced": replaced},
        {"confirmation_status": old},
    )
    return ConfirmationRequestResult(
        request_id=token.id,
        status="queued",
        expires_at=token.expires_at,
        notification_id=n.id,
        preview_url=None if settings.is_protected_env else link_for(settings, token.id),
    )


def revoke_link(
    session: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    reason: str,
    if_match: str | None,
) -> Shipment:
    s = ship.get_shipment(session, principal, shipment_id, NOTIFY, lock=True)
    check_if_match(if_match, s.row_version)
    if not ship.revoke_live_tokens(session, s.id, reason):
        raise conflict("There is no live confirmation link to revoke.", "NO_LIVE_LINK")
    if s.confirmation_status == "requested":
        s.confirmation_status = "not_requested"
    ship.audit_change(
        session, principal, s, "update", {"confirmation_link": "revoked"}, reason=reason
    )
    return s


def _resolve(
    session: Session, settings: DeliverySettings, token: str, *, lock: bool
) -> tuple[ConfirmationToken, Shipment]:
    """One answer for every failure: the caller learns nothing about why."""
    gone = not_found("This link is not valid. It may have expired or already been used.")
    if not 32 <= len(token) <= 100:
        raise gone
    query = select(ConfirmationToken).where(
        ConfirmationToken.token_hash == signing.token_hash(token)
    )
    if lock:
        query = query.with_for_update()
    t = session.scalars(query).first()
    if t is None or t.used_at or t.revoked_at or t.expires_at <= datetime.now(UTC):
        raise gone
    if not signing.verify(settings.signing_secret, TOKEN_PURPOSE, str(t.id), token):
        raise gone
    s = session.get(Shipment, t.shipment_id, with_for_update=lock)
    if s is None or s.cancelled_at or s.closed_at:
        raise gone
    return t, s


def public_view(session: Session, settings: DeliverySettings, token: str) -> PublicConfirmationView:
    t, s = _resolve(session, settings, token, lock=False)
    lines = ship.lines_out(session, s.items)
    d = session.get(Dispatch, s.dispatch_id)
    left = s.dispatch_at or (d.dispatched_at if d else None)
    return PublicConfirmationView(
        shipment_reference=s.shipment_number,
        dispatch_date=left.astimezone(BUSINESS_TZ).date() if left else None,
        transporter_name=s.transporter_name,
        lr_number=s.lr_gr_number,
        items=[
            PublicConfirmationLine(
                line_ref=i.line_no,
                description=lines[i.id].description or lines[i.id].sku,
                dispatched_quantity=lines[i.id].dispatched,
            )
            for i in s.items
        ],
        expires_at=t.expires_at,
    )


def _prepare_lines(
    s: Shipment, data: _ConfirmationBase
) -> list[tuple[ShipmentItem, Decimal, Decimal, str | None]]:
    by_ref = {i.line_no: i for i in s.items}
    given: dict[int, Any] = {}
    for idx, line in enumerate(data.items):
        item = by_ref.get(line.line_ref)
        if item is None:
            raise ship.validation_error("There is no such line.", f"items[{idx}].line_ref")
        if line.line_ref in given:
            raise ship.validation_error("Each line once only.", f"items[{idx}].line_ref")
        for q in (line.received_quantity, line.damaged_quantity):
            if q is not None and q.unit is not None and q.unit != (item.unit or q.unit):
                raise ship.validation_error(
                    f"Line {item.line_no} is counted in {item.unit}.", f"items[{idx}]"
                )
        received = line.received_quantity.value
        damaged = line.damaged_quantity.value if line.damaged_quantity else ZERO
        if received > item.quantity_dispatched:
            raise ship.validation_error(
                f"Line {item.line_no}: more than was sent "
                f"({item.quantity_dispatched.normalize():f}).",
                f"items[{idx}].received_quantity",
            )
        if damaged > received:
            raise ship.validation_error(
                f"Line {item.line_no}: damaged cannot exceed received.",
                f"items[{idx}].damaged_quantity",
            )
        given[line.line_ref] = (received, damaged, line.discrepancy_reason)
    default = ZERO if data.receipt_status == "not_received" else None
    out = []
    for item in s.items:
        received, damaged, reason = given.get(
            item.line_no,
            (item.quantity_dispatched if default is None else default, ZERO, None),
        )
        out.append((item, received, damaged, reason))

    complete = all(r == i.quantity_dispatched and dmg == 0 for i, r, dmg, _ in out)
    good = data.condition in (None, "good")
    if data.receipt_status == "received_complete" and not (complete and good):
        raise ship.validation_error(
            "Some quantities or the condition differ. Choose 'received with a difference'.",
            "receipt_status",
        )
    if data.receipt_status == "received_with_discrepancy" and complete and good:
        raise ship.validation_error(
            "Say which quantity was short or damaged, or what was wrong.", "items"
        )
    if data.receipt_status == "not_received" and any(r > 0 for _, r, _, _ in out):
        raise ship.validation_error(
            "Nothing can be received when the delivery did not arrive.", "receipt_status"
        )
    return out


def _apply(
    session: Session,
    s: Shipment,
    data: _ConfirmationBase,
    *,
    method: str,
    channel: str,
    token: ConfirmationToken | None,
    principal: Principal | None,
) -> DeliveryConfirmation:
    if s.confirmation_status not in ("not_requested", "requested"):
        raise conflict("The delivery has already been confirmed.", "ALREADY_CONFIRMED")
    now = datetime.now(UTC)
    if data.received_at and data.received_at > now + ship.FUTURE_SLACK:
        raise ship.validation_error("The receipt time cannot be in the future.", "received_at")
    lines = _prepare_lines(s, data)
    confirmation = DeliveryConfirmation(
        shipment_id=s.id,
        confirmation_channel=channel,
        receipt_status=data.receipt_status,
        customer_contact_id=token.contact_id if token else None,
        confirmer_name=data.confirmer_name,
        confirmer_phone=data.confirmer_phone,
        received_at=data.received_at,
        condition=data.condition,
        customer_remarks=data.notes,
        verification_method=method,
        token_id=token.id if token else None,
        recorded_by=principal.employee_id if principal else None,
        confirmed_at=now,
    )
    for item, received, damaged, reason in lines:
        short = item.quantity_dispatched - received
        confirmation.items.append(
            DeliveryConfirmationItem(
                shipment_item_id=item.id,
                quantity_received=received,
                quantity_damaged=damaged,
                quantity_short=short,
                condition_notes=reason,
            )
        )
        item.quantity_customer_confirmed = received
        item.quantity_damaged = damaged
        item.quantity_short = short
    session.add(confirmation)
    if token is not None:
        token.used_at = now
    ship.revoke_live_tokens(session, s.id, "Delivery confirmed")
    old = s.confirmation_status
    s.confirmation_status = {
        "received_complete": "confirmed",
        "received_with_discrepancy": "discrepancy",
        "not_received": "not_received",
    }[data.receipt_status]
    if data.receipt_status != "not_received":
        ship.customer_delivered(session, s, data.received_at or now)
    session.flush()
    ship.audit_change(
        session,
        principal,
        s,
        "status_change",
        {
            "confirmation_status": s.confirmation_status,
            "confirmation_id": confirmation.id,
            "method": method,
            "lines": [
                {"line": i.line_no, "received": f"{r:f}", "damaged": f"{dmg:f}"}
                for i, r, dmg, _ in lines
            ],
        },
        {"confirmation_status": old},
        reason=None if principal else "Customer confirmation through a secure link",
    )
    return confirmation


def submit_public(
    session: Session, settings: DeliverySettings, token: str, data: PublicConfirmationSubmit
) -> DeliveryConfirmation:
    t, s = _resolve(session, settings, token, lock=True)
    if data.otp:
        raise ship.validation_error("No code is needed for this link.", "otp")
    return _apply(
        session, s, data, method="secure_token", channel="secure_link", token=t, principal=None
    )


def record_by_staff(
    session: Session, principal: Principal, shipment_id: uuid.UUID, data: StaffConfirmationCreate
) -> DeliveryConfirmation:
    s = ship.get_shipment(session, principal, shipment_id, ship.MANAGE, lock=True)
    ship.require_active(s, "take a confirmation")
    return _apply(
        session,
        s,
        data,
        method="staff_recorded",
        channel="employee_entry",
        token=None,
        principal=principal,
    )


def confirmations_out(
    session: Session, s: Shipment, rows: list[DeliveryConfirmation]
) -> list[DeliveryConfirmationOut]:
    people = docs.people_for(session, *(c.recorded_by for c in rows))
    lines = ship.lines_out(session, s.items)
    out = []
    for c in rows:
        detail = []
        for ci in c.items:
            base = lines[ci.shipment_item_id]
            unit = base.dispatched.unit
            detail.append(
                base.model_copy(
                    update={
                        "customer_received": stock.qty(ci.quantity_received, unit),
                        "damaged": stock.qty(ci.quantity_damaged, unit),
                        "short": stock.qty(ci.quantity_short, unit),
                    }
                )
            )
        out.append(
            DeliveryConfirmationOut(
                id=c.id,
                shipment_id=c.shipment_id,
                receipt_status=c.receipt_status,
                confirmer_name=c.confirmer_name,
                confirmer_phone=c.confirmer_phone,
                confirmed_at=c.confirmed_at or c.created_at,
                received_at=c.received_at,
                condition=c.condition,
                notes=c.customer_remarks,
                verification_method=c.verification_method,  # type: ignore[arg-type]
                recorded_by=people.get(c.recorded_by) if c.recorded_by else None,
                items=detail,
            )
        )
    return out


def list_confirmations(session: Session, s: Shipment) -> list[DeliveryConfirmation]:
    return list(
        session.scalars(
            select(DeliveryConfirmation)
            .where(DeliveryConfirmation.shipment_id == s.id)
            .order_by(DeliveryConfirmation.created_at.desc())
        )
    )


# --- notifications ----------------------------------------------------------------------------
def list_notifications(session: Session, s: Shipment) -> list[NotificationOut]:
    rows = list(
        session.scalars(
            select(NotificationEvent)
            .where(NotificationEvent.shipment_id == s.id)
            .order_by(NotificationEvent.created_at.desc())
        )
    )
    contacts = {
        c.id: c
        for c in session.scalars(
            select(Contact).where(Contact.id.in_({n.contact_id for n in rows if n.contact_id}))
        )
    }
    people = docs.people_for(session, *(n.created_by for n in rows))
    out = []
    for n in rows:
        contact = contacts.get(n.contact_id) if n.contact_id else None
        out.append(
            NotificationOut(
                id=n.id,
                channel=n.channel,
                template_code=n.template_code,
                event_type=n.event_type,
                language=n.language,
                recipient=whatsapp.mask_phone(contact.whatsapp_phone or "") if contact else None,
                recipient_name=contact.full_name if contact else None,
                send_status=n.send_status,
                provider=n.provider,
                sent_at=n.sent_at,
                failure_reason=n.failure_reason,
                created_by=people.get(n.created_by) if n.created_by else None,
                created_at=n.created_at,
            )
        )
    return out


def _fail(n: NotificationEvent, reason: str) -> None:
    n.send_status = "failed"
    n.failure_reason = reason


def send_notification(
    session: Session,
    settings: DeliverySettings,
    notification_id: uuid.UUID,
    provider: whatsapp.WhatsAppProvider | None = None,
) -> None:
    """Worker step. Safe to repeat: a notification that is no longer queued is skipped."""
    n = session.get(NotificationEvent, notification_id, with_for_update=True)
    if n is None or n.send_status != "queued":
        return
    contact = session.get(Contact, n.contact_id) if n.contact_id else None
    if contact is None or not contact.whatsapp_phone or contact.whatsapp_opt_in_at is None:
        _fail(n, "The contact no longer has a WhatsApp number with opt-in.")
        return
    params = {k: str(v) for k, v in n.payload.items()}
    if n.confirmation_token_id is not None:
        t = session.get(ConfirmationToken, n.confirmation_token_id)
        if t is None or t.used_at or t.revoked_at or t.expires_at <= datetime.now(UTC):
            _fail(n, "The confirmation link was replaced, used or expired before sending.")
            return
        params["link"] = link_for(settings, t.id)
    provider = provider or whatsapp.provider_for(settings)
    text = whatsapp.render(n.event_type, n.language, params)
    try:
        message_id = provider.send(
            to=contact.whatsapp_phone,
            text=text,
            template=n.template_code,
            idempotency_key=str(n.id),
        )
    except whatsapp.PermanentSendError as exc:
        _fail(n, str(exc)[:500])
        return
    n.send_status = "sent"
    n.provider = provider.name
    n.provider_message_id = message_id
    n.sent_at = datetime.now(UTC)
    n.failure_reason = None


def outbox_handler(
    settings_factory: Callable[[], DeliverySettings] = DeliverySettings,
) -> outbox.Handler:
    """Outbox handler for topic whatsapp.send; runs in the relay's own transaction."""
    settings = cache(settings_factory)

    def handle(message: outbox.OutboxMessage) -> None:
        session = Session.object_session(message)
        assert session is not None
        send_notification(session, settings(), uuid.UUID(message.payload["notification_id"]))

    return handle
