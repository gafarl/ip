"""Run the connector: `python -m gbo_tally_connector [--once]`.

Configure with GBO_CONNECTOR_* environment variables (see docs/runbooks/tally-connector.md).
"""

from __future__ import annotations

import argparse
import logging
import time

import httpx

from gbo_tally_connector.client import ApiClient
from gbo_tally_connector.config import from_env
from gbo_tally_connector.runner import run_once
from gbo_tally_connector.sources import FixtureSource, Source, TallySource

logger = logging.getLogger("gbo.connector")


def main() -> None:
    parser = argparse.ArgumentParser(description="GBO-IP TallyPrime connector")
    parser.add_argument("--once", action="store_true", help="run one polling cycle and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    config = from_env()
    source: Source = (
        FixtureSource(config.fixture_dir)  # type: ignore[arg-type]
        if config.source == "fixture"
        else TallySource(config.tally_url)
    )
    api = ApiClient(config)
    while True:
        try:
            outcome = run_once(api, source)
            logger.info("cycle: %s", outcome)
        except httpx.HTTPError as exc:
            logger.warning(
                "GBO-IP API not reachable or refused the request: %s", type(exc).__name__
            )
        if args.once:
            return
        time.sleep(config.poll_seconds)


if __name__ == "__main__":
    main()
