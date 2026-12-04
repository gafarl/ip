# Runbook: the TallyPrime connector

The connector (`connectors/tally-windows`, package `gbo_tally_connector`) runs on the office PC next to TallyPrime. It only calls out to the GBO-IP API over HTTPS. Nothing connects in to it.

> Reading data from GBO's TallyPrime is **not built yet** (D13). Today the connector can:
> - send heartbeats;
> - run connection tests;
> - export made-up fixture files, for development.
>
> Do not point it at GBO's production API until D13 is done.

## Register

1. A super admin opens **Finance & Tally → Tally sync**, enters a connector name and clicks **Register connector**.
2. Copy the **connector ID** and the **credential** shown. The credential is shown **once** and cannot be recovered. Only a hash is stored.
3. Register the Tally company: its name exactly as in Tally, the connector that serves it, and optionally its GUID and financial year. Mark the primary company.

## Configure

Set these environment variables for the account that runs the connector:

| Variable | Value |
|---|---|
| `GBO_CONNECTOR_API_URL` | The GBO-IP address, e.g. `https://gbo-ip.example`. Plain `http` is allowed only for `localhost`. |
| `GBO_CONNECTOR_ID` | The connector ID from registration. |
| `GBO_CONNECTOR_CREDENTIAL_FILE` | A file holding the credential, readable only by the service account (preferred). |
| `GBO_CONNECTOR_CREDENTIAL` | Or the credential itself (development only). |
| `GBO_CONNECTOR_TALLY_URL` | Default `http://127.0.0.1:9000`. Must be this PC or a private office address. Anything else is refused. |
| `GBO_CONNECTOR_SOURCE` | `tally` (default) or `fixture`. |
| `GBO_CONNECTOR_FIXTURE_DIR` | For `fixture`: a folder of `<type>.json` files (see `connectors/tally-windows/tests/fixtures/sample`). |
| `GBO_CONNECTOR_POLL_SECONDS` | Default 60. |

**Never** open TallyPrime's port (9000) on the router or firewall. The connector does not need it.

## Run

Run one cycle (heartbeat, then at most one job):

```bash
uv run python -m gbo_tally_connector --once
```

Run continuously, polling every `GBO_CONNECTOR_POLL_SECONDS`:

```bash
uv run python -m gbo_tally_connector
```

The import runs in the worker. In development, relay the outbox once:

```bash
GBO_DATABASE_URL=... uv run python -m gbo_worker
```

Packaging as a Windows service (for example with NSSM or a scheduled task) is decided with GBO's IT after D13.

## Local end-to-end test with fictional data

1. Start the API and web app, and sign in as a super admin (development sign-in).
2. Register a connector and a company as above.
3. Set `GBO_CONNECTOR_API_URL=http://localhost:8000` and `GBO_CONNECTOR_SOURCE=fixture`, and point `GBO_CONNECTOR_FIXTURE_DIR` at the sample fixtures.
4. Request a sync in the UI, run the connector with `--once`, then run the worker once.
5. The run page should show `Succeeded`, 10 records read, and every reconciliation line matching.

## When something is wrong

| Symptom | Check |
|---|---|
| Connector shows **Never connected** or **Not heard from** | Is the service running? Can the PC reach the API (proxy, firewall)? The connector logs `GBO-IP API not reachable or refused the request`. |
| Connector shows **Tally not answering** | Is TallyPrime open, with its HTTP port enabled on this PC? Is `GBO_CONNECTOR_TALLY_URL` right? |
| 401 from the API | The credential was rotated more than 24 hours ago or revoked. Issue a new one (**New credential**) and update the file. Refused credentials appear in the audit log. |
| Run stuck on **Waiting for connector** | The connector is not polling. See the first row. A run can be cancelled. |
| Run **Failed** after 3 tries | The connector leased the job but never finished it. Check its log on the PC. |
| Run **Partly imported** | Open the run: rejected records list the field and the reason. "Does it add up?" shows which type differs. Fix the data in Tally, sync again, then mark the error resolved. |
| A laptop or PC with the credential is lost | **Revoke** the connector at once. This cancels its queued work. Register a new one. |

## Rotating the credential

1. Click **New credential** on the connector.
2. Copy the new credential into the credential file on the PC.
3. Restart the connector.

The old credential keeps working for 24 hours, then stops.
