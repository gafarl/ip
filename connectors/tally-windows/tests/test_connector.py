"""Connector unit tests. Fictional data only; no TallyPrime and no GBO-IP server needed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from gbo_tally_connector.client import ApiClient
from gbo_tally_connector.config import Config, ConfigError, check_tally_url, from_env
from gbo_tally_connector.runner import run_once
from gbo_tally_connector.sources import FixtureSource, SourceUnavailable, TallySource

FIXTURES = Path(__file__).parent / "fixtures" / "sample"
CRED = "gtc_test-only-credential"


def config(**extra: Any) -> Config:
    base: dict[str, Any] = {
        "api_base_url": "https://gbo-ip.example.test",
        "connector_id": "00000000-0000-0000-0000-000000000001",
        "credential": CRED,
    }
    return Config(**{**base, **extra})


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000",
        "http://localhost:9000",
        "http://192.168.1.20:9000",
        "http://10.0.0.5:9000",
    ],
)
def test_tally_url_local_only_allows_local(url: str) -> None:
    assert check_tally_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://203.0.113.10:9000",
        "http://8.8.8.8:9000",
        "http://tally.example.com:9000",
        "https://127.0.0.1:9000",
    ],
)
def test_tally_url_refuses_internet(url: str) -> None:
    with pytest.raises(ConfigError):
        check_tally_url(url)


def test_config_rules() -> None:
    with pytest.raises(ConfigError):
        config(api_base_url="http://gbo-ip.example.test")  # plain http off localhost
    with pytest.raises(ConfigError):
        config(credential="not-a-credential")
    with pytest.raises(ConfigError):
        config(source="fixture")  # needs a folder
    assert CRED not in repr(config())  # the credential never appears in logs
    loaded = from_env(
        {
            "GBO_CONNECTOR_API_URL": "http://localhost:8000",
            "GBO_CONNECTOR_ID": "abc",
            "GBO_CONNECTOR_CREDENTIAL": CRED,
            "GBO_CONNECTOR_SOURCE": "fixture",
            "GBO_CONNECTOR_FIXTURE_DIR": str(FIXTURES),
        }
    )
    assert loaded.source == "fixture" and loaded.fixture_dir == FIXTURES


def test_tally_source_checks_reachability_only() -> None:
    answering = TallySource(
        "http://127.0.0.1:9000",
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="anything"))),
    )
    assert answering.check() == (True, [], {"tally_reachable": True, "http_status": 200})

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    silent = TallySource("http://127.0.0.1:9000", httpx.Client(transport=httpx.MockTransport(down)))
    assert silent.check()[0] is False
    with pytest.raises(SourceUnavailable, match="D13"):
        list(answering.export("ledgers", {}))


class FakeApi:
    """Records what the runner sends instead of calling a server."""

    def __init__(self, job: dict[str, Any] | None) -> None:
        self.job = job
        self.beats: list[str] = []
        self.batches: list[tuple[int, str, int]] = []
        self.results: list[dict[str, Any]] = []

    def heartbeat(self, status: str, companies: list[str], diagnostics: dict[str, Any]) -> None:
        self.beats.append(status)

    def next_job(self) -> dict[str, Any] | None:
        return self.job

    def upload_batch(self, job_id: str, no: int, kind: str, records: list[Any]) -> None:
        self.batches.append((no, kind, len(records)))

    def submit_result(self, job_id: str, result: dict[str, Any]) -> None:
        self.results.append(result)


def run(job: dict[str, Any] | None, source: Any = None) -> FakeApi:
    api = FakeApi(job)
    run_once(api, source or FixtureSource(FIXTURES))  # type: ignore[arg-type]
    return api


def test_runner_refuses_unknown_jobs() -> None:
    api = run({"id": "j1", "job_type": "run_command", "payload": {"command": "anything"}})
    assert api.results[0]["status"] == "failed"
    assert api.results[0]["errors"][0]["error_code"] == "UNSUPPORTED_JOB"
    assert run(None).results == []


def test_runner_exports_in_batches_with_control_totals() -> None:
    job = {
        "id": "j2",
        "job_type": "export_tally_data",
        "payload": {
            "schema_version": "gbo.tally.v1",
            "data_scope": ["ledgers", "sales_invoices", "outstanding", "something_else"],
            "max_batch_records": 2,
        },
    }
    api = run(job)
    assert api.batches == [
        (1, "ledgers", 2),
        (2, "ledgers", 1),
        (3, "sales_invoices", 2),
        (4, "sales_invoices", 1),
        (5, "outstanding", 2),
    ]
    result = api.results[0]
    assert result["status"] == "succeeded" and result["records_read"] == 8
    assert result["control_totals"] == [
        {"record_type": "ledgers", "count": 3},
        {"record_type": "sales_invoices", "count": 3, "amount": "2620.50"},
        {"record_type": "outstanding", "count": 2, "amount": "1300.00"},
    ]


def test_runner_reports_tally_export_not_available() -> None:
    source = TallySource(
        "http://127.0.0.1:9000",
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
    )
    job = {
        "id": "j3",
        "job_type": "export_tally_data",
        "payload": {"schema_version": "gbo.tally.v1", "data_scope": ["ledgers"]},
    }
    api = run(job, source)
    assert api.results[0]["errors"][0]["error_code"] == "SOURCE_UNAVAILABLE"


def test_client_sends_the_credential_as_bearer() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"job": None})

    http = httpx.Client(
        base_url="https://gbo-ip.example.test", transport=httpx.MockTransport(handler)
    )
    assert ApiClient(config(), http).next_job() is None
    assert seen[0].headers["Authorization"] == f"Bearer {CRED}"
    assert seen[0].url.path == "/api/v1/tally/connector/jobs/next"
