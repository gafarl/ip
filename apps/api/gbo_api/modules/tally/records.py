"""The normalised record format the connector uploads: `gbo.tally.v1`.

This is GBO-IP's own contract, not Tally's. The Windows connector turns whatever TallyPrime
returns into these records; how it reads TallyPrime is decided only after GBO's real
installation is inspected (D13). Every record is keyed on Tally's stable GUID, never on the
voucher number alone, because voucher numbers restart each financial year.

Amounts are positive decimal strings in INR with at most two decimals.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SCHEMA_VERSION = "gbo.tally.v1"
RecordType = Literal["ledgers", "sales_invoices", "receipts", "credit_notes", "outstanding"]
RECORD_TYPES: tuple[RecordType, ...] = (
    "ledgers",
    "sales_invoices",
    "receipts",
    "credit_notes",
    "outstanding",
)

Guid = Annotated[str, StringConstraints(min_length=1, max_length=100, strip_whitespace=True)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=300, strip_whitespace=True)]
Ref = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
Gstin = Annotated[str, StringConstraints(pattern=r"^[0-9A-Z]{15}$", to_upper=True)]
Amount = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LedgerRecord(_Record):
    guid: Guid
    name: Name
    parent_group: Name | None = None
    gstin: Gstin | None = None
    master_id: Ref | None = None


class _Voucher(_Record):
    guid: Guid
    voucher_type: Name
    voucher_number: Ref
    voucher_date: date
    party_ledger_guid: Guid | None = None
    party_ledger_name: Name
    amount: Amount
    is_cancelled: bool = False


class SalesInvoiceRecord(_Voucher):
    due_date: date | None = None
    reference: Ref | None = None


class Allocation(_Record):
    bill_reference: Ref
    amount: Amount


class ReceiptRecord(_Voucher):
    reference: Ref | None = None
    allocations: list[Allocation] = Field(default_factory=list, max_length=500)


class CreditNoteRecord(_Voucher):
    against_bill_reference: Ref | None = None
    reference: Ref | None = None


class OutstandingRecord(_Record):
    as_of_date: date
    party_ledger_guid: Guid
    party_ledger_name: Name
    bill_reference: Ref
    bill_date: date | None = None
    due_date: date | None = None
    original_amount: Amount | None = None
    pending_amount: Amount


RECORD_MODELS: dict[str, type[_Record]] = {
    "ledgers": LedgerRecord,
    "sales_invoices": SalesInvoiceRecord,
    "receipts": ReceiptRecord,
    "credit_notes": CreditNoteRecord,
    "outstanding": OutstandingRecord,
}


def record_key(record_type: str, raw: object) -> str | None:
    """A short key to identify a rejected record in a sync error (never the whole record)."""
    if not isinstance(raw, dict):
        return None
    if record_type == "outstanding":
        parts = (raw.get("party_ledger_guid"), raw.get("bill_reference"))
        return "/".join(str(p) for p in parts if p)[:200] or None
    value = raw.get("guid")
    return str(value)[:200] if value else None
