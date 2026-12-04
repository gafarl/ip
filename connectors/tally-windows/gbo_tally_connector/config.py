"""Connector configuration, from environment variables (GBO_CONNECTOR_*).

The credential is read from GBO_CONNECTOR_CREDENTIAL or from the file named by
GBO_CONNECTOR_CREDENTIAL_FILE (preferred on Windows: a file only the service account can read).
It is never logged.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_NAMES = {"localhost"}
# Loopback and the office (RFC 1918) ranges only. Python's `is_private` also accepts
# documentation and other reserved ranges, which is looser than wanted here.
OFFICE_NETWORKS = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


class ConfigError(ValueError):
    pass


def _is_local_host(host: str) -> bool:
    if host.lower() in LOCAL_NAMES:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or any(address in net for net in OFFICE_NETWORKS)


def check_tally_url(url: str) -> str:
    """TallyPrime must be reached on this PC or the office network, never the internet."""
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ConfigError("tally_url must look like http://127.0.0.1:9000")
    if not _is_local_host(parts.hostname):
        raise ConfigError(
            "tally_url must be this PC (127.0.0.1) or a private office address; "
            "TallyPrime's port must never be exposed to the internet."
        )
    return url.rstrip("/")


def check_api_url(url: str) -> str:
    parts = urlsplit(url)
    if not parts.hostname:
        raise ConfigError("api_base_url is not a URL.")
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ConfigError("api_base_url must use https (plain http only for localhost).")
    return url.rstrip("/")


@dataclass(frozen=True)
class Config:
    api_base_url: str
    connector_id: str
    credential: str = field(repr=False)
    tally_url: str = "http://127.0.0.1:9000"
    source: str = "tally"  # "tally" or "fixture"
    fixture_dir: Path | None = None
    poll_seconds: int = 60
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        check_api_url(self.api_base_url)
        check_tally_url(self.tally_url)
        if not self.credential.startswith("gtc_"):
            raise ConfigError("The connector credential is missing or malformed.")
        if self.source not in ("tally", "fixture"):
            raise ConfigError("source must be 'tally' or 'fixture'.")
        if self.source == "fixture" and (self.fixture_dir is None or not self.fixture_dir.is_dir()):
            raise ConfigError("source 'fixture' needs fixture_dir pointing at a folder.")


def from_env(env: dict[str, str] | None = None) -> Config:
    values = dict(os.environ if env is None else env)

    def need(name: str) -> str:
        value = values.get(name, "").strip()
        if not value:
            raise ConfigError(f"{name} is required.")
        return value

    credential = values.get("GBO_CONNECTOR_CREDENTIAL", "").strip()
    credential_file = values.get("GBO_CONNECTOR_CREDENTIAL_FILE", "").strip()
    if not credential and credential_file:
        credential = Path(credential_file).read_text(encoding="utf-8").strip()
    fixture_dir = values.get("GBO_CONNECTOR_FIXTURE_DIR", "").strip()
    return Config(
        api_base_url=need("GBO_CONNECTOR_API_URL"),
        connector_id=need("GBO_CONNECTOR_ID"),
        credential=credential,
        tally_url=values.get("GBO_CONNECTOR_TALLY_URL", "http://127.0.0.1:9000").strip(),
        source=values.get("GBO_CONNECTOR_SOURCE", "tally").strip(),
        fixture_dir=Path(fixture_dir) if fixture_dir else None,
        poll_seconds=int(values.get("GBO_CONNECTOR_POLL_SECONDS", "60")),
    )
