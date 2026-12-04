"""Where the connector reads records from.

- FixtureSource: fictional `gbo.tally.v1` JSON files, for development and tests.
- TallySource: TallyPrime on this PC or the office network. It can only check that
  TallyPrime answers. Exporting is NOT built: the request and response format must be
  confirmed against GBO's real installation first (D13), not assumed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

import httpx

from gbo_tally_connector.config import check_tally_url

RECORD_TYPES = ("ledgers", "sales_invoices", "receipts", "credit_notes", "outstanding")


class SourceUnavailable(RuntimeError):
    """The source cannot do this (yet). The message is safe to send to the server."""


class Source(Protocol):
    def check(self) -> tuple[bool, list[str], dict[str, Any]]:
        """(reachable, company names seen, diagnostics). Never raises for a down source."""
        ...

    def export(self, record_type: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]: ...


class FixtureSource:
    """Reads `<record_type>.json` (a JSON list of records) from a folder of fictional data."""

    def __init__(self, folder: Path, company_names: list[str] | None = None) -> None:
        self.folder = folder
        self.company_names = company_names or ["Fixture company (fictional)"]

    def check(self) -> tuple[bool, list[str], dict[str, Any]]:
        return True, self.company_names, {"source": "fixture"}

    def export(self, record_type: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        if record_type not in RECORD_TYPES:
            raise SourceUnavailable(f"Unknown record type {record_type!r}.")
        path = self.folder / f"{record_type}.json"
        if not path.exists():
            return
        records = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            raise SourceUnavailable(f"{path.name} must hold a JSON list.")
        yield from records


class TallySource:
    """TallyPrime's local port. Only a reachability check is implemented (D13)."""

    def __init__(self, tally_url: str, http: httpx.Client | None = None) -> None:
        self.tally_url = check_tally_url(tally_url)
        self.http = http or httpx.Client(timeout=5.0)

    def check(self) -> tuple[bool, list[str], dict[str, Any]]:
        try:
            response = self.http.get(self.tally_url)
        except httpx.HTTPError as exc:
            return False, [], {"tally_reachable": False, "error": type(exc).__name__}
        # Any HTTP answer means something listens there. Nothing is read from the body:
        # TallyPrime's response format is not assumed until it is checked on GBO's install.
        return True, [], {"tally_reachable": True, "http_status": response.status_code}

    def export(self, record_type: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        raise SourceUnavailable(
            "Reading data from TallyPrime is not available yet: it will be built after "
            "GBO's TallyPrime installation has been inspected (D13)."
        )
