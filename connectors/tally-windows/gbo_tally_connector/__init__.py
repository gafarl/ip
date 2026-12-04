"""GBO-IP TallyPrime connector (phase 5, ADR 0009).

Runs on the Windows PC where TallyPrime is installed. It:

- only makes outbound HTTPS calls to the GBO-IP API; nothing connects in to it;
- reads TallyPrime only on that PC or its local network, never over the internet;
- runs only the fixed job types below, with payloads that say what to read, never how;
- uploads records in GBO-IP's own `gbo.tally.v1` format.

Reading TallyPrime itself is NOT built yet: how to read GBO's installation is decided only
after it is inspected (D13). Until then the connector can test that TallyPrime answers on
the local network and can export from fictional fixture files for development.
"""

__version__ = "0.1.0"
