"""Relay the outbox once, without Celery (local development).

GBO_DATABASE_URL=... python -m gbo_worker
"""

from __future__ import annotations

import json
import os

from gbo_api.shared.database import make_engine, make_sessionmaker
from gbo_api.shared.observability import configure_logging
from gbo_worker import jobs
from gbo_worker.handlers import HANDLERS


def main() -> None:
    configure_logging(os.environ.get("GBO_LOG_LEVEL", "INFO"), json_output=False)
    url = os.environ.get("GBO_DATABASE_URL")
    if not url:
        raise SystemExit("GBO_DATABASE_URL is required.")
    print(json.dumps(jobs.relay_outbox(make_sessionmaker(make_engine(url)), HANDLERS)))


if __name__ == "__main__":
    main()
