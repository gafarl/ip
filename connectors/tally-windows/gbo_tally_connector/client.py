"""The GBO-IP API, as the connector sees it: four outbound calls."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from gbo_tally_connector import __version__
from gbo_tally_connector.config import Config

API_PREFIX = "/api/v1/tally/connector"


class ApiClient:
    def __init__(self, config: Config, http: httpx.Client | None = None) -> None:
        self.config = config
        self.http = http or httpx.Client(
            base_url=config.api_base_url, timeout=config.timeout_seconds
        )
        self._headers = {
            "Authorization": f"Bearer {config.credential}",
            "User-Agent": f"gbo-tally-connector/{__version__}",
        }

    def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        response = self.http.post(f"{API_PREFIX}{path}", json=body, headers=self._headers)
        response.raise_for_status()
        return response

    def heartbeat(
        self, status: str, companies: list[str], diagnostics: dict[str, Any]
    ) -> dict[str, Any]:
        body = {
            "connector_id": self.config.connector_id,
            "version": __version__,
            "status": status,
            "tally_company_names": companies,
            "observed_at": datetime.now(UTC).isoformat(),
            "diagnostics": diagnostics,
        }
        return self._post("/heartbeat", body).json()  # type: ignore[no-any-return]

    def next_job(self) -> dict[str, Any] | None:
        response = self.http.get(f"{API_PREFIX}/jobs/next", headers=self._headers)
        response.raise_for_status()
        return response.json().get("job")  # type: ignore[no-any-return]

    def upload_batch(
        self, job_id: str, batch_no: int, record_type: str, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        body = {
            "batch_no": batch_no,
            "schema_version": "gbo.tally.v1",
            "record_type": record_type,
            "records": records,
        }
        return self._post(f"/jobs/{job_id}/batches", body).json()  # type: ignore[no-any-return]

    def submit_result(self, job_id: str, result: dict[str, Any]) -> None:
        self._post(f"/jobs/{job_id}/result", result)
