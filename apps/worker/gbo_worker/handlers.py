"""Outbox topic -> handler registry.

whatsapp.send (phase 4b): sends a queued customer WhatsApp message through the provider
adapter (development: a log-only fake that sends nothing). Settings are read from GBO_*
environment variables on first use.
tally.import (phase 5): imports the batches a Tally connector uploaded into snapshots.
A message whose topic has no handler is retried with backoff and then
dead-lettered for human review: it is never silently dropped.
"""

from __future__ import annotations

from gbo_api.modules.logistics.delivery import TOPIC as WHATSAPP_TOPIC
from gbo_api.modules.logistics.delivery import outbox_handler
from gbo_api.modules.tally import importer as tally_importer
from gbo_api.modules.tally.connector import IMPORT_TOPIC as TALLY_IMPORT_TOPIC
from gbo_api.shared.outbox import Handler

HANDLERS: dict[str, Handler] = {
    WHATSAPP_TOPIC: outbox_handler(),
    TALLY_IMPORT_TOPIC: tally_importer.outbox_handler(),
}
