# GBO Integrated Platform (GBO-IP)

Internal operations platform for GBO. Phase 1 is the platform foundation: sign-in, employees, roles with record scopes, audit log, health checks and the app shell. Business modules arrive in later phases (see `docs/specs/GBO_IP_Developer_Master_Build_Prompt_v1.0.md`).

TallyPrime remains the accounting book of record. Its local interface must never be exposed publicly.

## Layout

| Path | What |
|---|---|
| `apps/api` | FastAPI service (`gbo_api`) |
| `apps/worker` | Celery worker and scheduler (`gbo_worker`): outbox relay, idempotency-key purge |
| `connectors/tally-windows` | TallyPrime connector (`gbo_tally_connector`) for the office PC next to Tally: outbound calls only |
| `apps/web` | Next.js web app |
| `database/migrations` | Alembic migrations. `0001` applies GBO's supplied SQL unchanged (checksum-verified) |
| `database/seed/dev_seed.py` | Fictional development users. Refuses to run outside development/test |
| `infra/docker` | Dockerfiles for api, worker and web |
| `docs/` | Specs as supplied, spec review, decisions (ADRs), draft role matrix, proposed API additions |

## Requirements

Python 3.12 with [uv](https://docs.astral.sh/uv/) 0.13+, Node.js 20.20+. Docker is optional.

## Quick start with Docker

```bash
cp .env.example .env        # set POSTGRES_PASSWORD
docker compose up --build
docker compose run --rm seed
```

Open http://localhost:3000 and sign in with `DEV-ADMIN`. All ports bind to 127.0.0.1.

Seeded development users (fictional, development only):

| Code | Role | Scope |
|---|---|---|
| `DEV-ADMIN` | Super Admin | company |
| `DEV-AUDITOR` | Auditor | company |
| `DEV-SALESMGR` | Sales Manager | company: assigns leads, reviews duplicates, approves discounts |
| `DEV-SALESMGR2` | Sales Manager | company: a second approver, because nobody can approve their own request |
| `DEV-SALES` | Sales Executive | assigned records only: sees the leads and accounts they own |
| `DEV-WAREHOUSE` | Warehouse Operator | company: receives and moves stock, registers batches, requests adjustments, plans dispatches |
| `DEV-DISPATCH` | Dispatch / Logistics | company: plans and progresses dispatches |
| `DEV-PRODMGR` | Production Manager | company: releases or quarantines batches and approves adjustments (not their own) |

The seed also adds a fictional catalogue: `DEV-BIONPK` (1 litre and 5 litre variants, priced on "Dev general price list (fictional)") and `DEV-SOILMIX` (25 kg bag, deliberately unpriced so you can see the no-list-price approval). No GST rates are seeded; enter only rates GBO finance confirms. The seed creates no customers: add one under CRM & Customers before quoting.

For inventory it adds two fictional facilities (`DEV-WH1`, `DEV-WH2`), batches `DEV-B-001` and `DEV-S-001` (released) and `DEV-B-002` (awaiting quality release, so it is on hand but not available), and opening stock. To try a dispatch, confirm an order for the 1 litre or 25 kg bag, then open Dispatch & Logistics → Ready to dispatch.

## Quick start without Docker

```bash
uv sync
uv run python scripts/dev_db.py          # embedded PostgreSQL, migrated; prints the database URL
```

Create `.env.local` in the repository root:

```
GBO_ENV=development
GBO_AUTH_MODE=dev
GBO_DATABASE_URL=<the URL printed above>
```

Then:

```bash
GBO_ENV=development GBO_DATABASE_URL='<url>' uv run python database/seed/dev_seed.py
uv run uvicorn --factory gbo_api.main:create_app --port 8000 --env-file .env.local
```

And in `apps/web`, with `NEXT_PUBLIC_GBO_AUTH_MODE=dev` in `apps/web/.env.development.local`:

```bash
npm install && npm run dev
```

Messages to customers (phase 4b) are queued in the outbox. To send them once through the log-only WhatsApp provider, which sends nothing and logs a masked number:

```bash
set -a && . ./.env.local && set +a && uv run python -m gbo_worker
```

When you ask a customer to confirm a delivery in development, the shipment page shows the customer's link so you can open it without a phone. Uploaded files are kept in `.data/files` (git-ignored).

Manufacturing (phase 6a): approve a BOM (a second person), plan and release a production order, issue materials, complete it, record QC tests, then release the output batch (someone other than who completed it). See `docs/decisions/0010-manufacturing-qc-provisional-rules.md`.

Agronomy (phase 6b): register a farm, open a case, add a recommendation (it is always pending), then sign in as a different person with the reviewer role to approve or reject it, and record the follow-up outcome. Use made-up data only. See `docs/decisions/0011-agronomy-review-provisional-rules.md`.

Command Centre (phase 7): sign in as `DEV-ADMIN` or `DEV-AUDITOR` (all five sections) or `DEV-SALESMGR` (sales, stock, dispatch only), open Command Centre, change the dates or facility, use the "Download CSV" and "Open" buttons on a section (eight reports in all), then download from Reports and find the entry in the audit log. Definitions are draft. See `docs/decisions/0012-command-centre-provisional-rules.md`.

TallyPrime (phase 5): register a connector and a company under **Finance & Tally → Tally sync**, then run the connector against the made-up fixtures and relay the outbox to import. See `docs/runbooks/tally-connector.md`. Reading GBO's real Tally is not built yet (D13).

Stop the embedded database with `uv run python scripts/dev_db.py --stop`.

## Checks

Backend (tests start their own embedded PostgreSQL unless `GBO_TEST_DATABASE_URL` is set):

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

Web:

```bash
cd apps/web && npm run lint && npm run typecheck && npm test && npm run build
```

CI (`.github/workflows/ci.yml`) runs all of the above against PostgreSQL 16, audits Python and npm dependencies, builds the three images and scans them with Trivy.

## Configuration

All settings are environment variables prefixed `GBO_` (see `.env.example` and `apps/api/gbo_api/config.py`).

- `GBO_ENV` defaults to `production`.
- `GBO_AUTH_MODE=dev` (header sign-in) is refused when `GBO_ENV` is `staging` or `production`.
- `GBO_AUTH_MODE=oidc` needs `GBO_OIDC_ISSUER` and `GBO_OIDC_AUDIENCE`. MFA is required for the roles in `GBO_MFA_REQUIRED_ROLES`.
- API docs are served at `/api/v1/docs` outside production.
- Delivery links and files (phase 4b, ADR 0008): `GBO_SIGNING_KEY` (at least 32 characters) signs confirmation links and upload URLs, and is required in staging and production. `GBO_PUBLIC_WEB_URL` is where customer links point (https in staging and production). `GBO_WHATSAPP_PROVIDER` and `GBO_FILE_STORAGE_BACKEND` default to `log` and `local` in development and test, and to `none` in staging and production, which refuse `log` and `local`: no real WhatsApp provider or object storage has been chosen yet.

## Rules for contributors

- Never commit secrets or `.env` files.
- Never edit `database/baseline/` or migration `0001`; add a new migration.
- Don't invent GBO employees, customers, balances, product specs or thresholds. Leave a clear placeholder and raise it as a question.
- No HubSpot, Neodove or Odoo dependencies.
