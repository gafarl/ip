"""WhatsApp behind a provider adapter (D11 default: log-only fake until the BSP is chosen).

Template wording is a DRAFT for GBO to approve; WhatsApp Business templates must also be
approved by the provider before use. Only English is drafted: Hindi and Gujarati wording
must come from GBO, not be machine-written here.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Protocol

from gbo_api.config import DeliverySettings
from gbo_api.shared.errors import ApiError

logger = logging.getLogger("gbo.whatsapp")

TEMPLATES: dict[str, dict[str, str]] = {
    "dispatch_update": {
        "en": (
            "Your order {order_ref} has been dispatched. Shipment {shipment_ref}, "
            "transporter {transporter}{lr}. {eta}"
        ),
    },
    "delivery_confirmation": {
        "en": (
            "Please confirm that you received shipment {shipment_ref} using this secure link: "
            "{link} . The link works once and expires on {expires}."
        ),
    },
}


class PermanentSendError(Exception):
    """The provider refused the message; retrying will not help."""


class WhatsAppProvider(Protocol):
    name: str

    def send(self, *, to: str, text: str, template: str, idempotency_key: str) -> str:
        """Send one message and return the provider's message id."""


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    return f"•••{digits[-4:]}" if len(digits) >= 4 else "•••"


class LogOnlyProvider:
    """Development fake: records that a message would be sent. Sends nothing."""

    name = "log"

    def send(self, *, to: str, text: str, template: str, idempotency_key: str) -> str:
        logger.info(
            "WhatsApp message NOT sent (log-only provider)",
            extra={
                "fields": {
                    "to": mask_phone(to),
                    "template": template,
                    "notification_id": idempotency_key,
                    "length": len(text),
                }
            },
        )
        return f"log-{uuid.uuid4()}"


def provider_for(settings: DeliverySettings) -> WhatsAppProvider:
    if settings.whatsapp == "log":
        return LogOnlyProvider()
    raise ApiError(
        503,
        "WHATSAPP_NOT_CONFIGURED",
        "WhatsApp sending is not configured in this environment.",
    )


def render(template: str, language: str, params: dict[str, str]) -> str:
    return TEMPLATES[template][language].format(**params)
