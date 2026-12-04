"""TallyPrime integration core (phase 5).

D13 (inspecting GBO's real TallyPrime install) is not answered. This migration builds the
parts that do not depend on Tally's own data shapes (docs/decisions/0009-tally-integration-core.md):
the connector's machine identity, its job queue, the staging of the normalised payloads it
uploads, and snapshot tables keyed on Tally's stable GUID instead of voucher numbers.

Changes (spec review section 4.8):
 1. Connectors: a registry with a hashed, rotatable credential and heartbeat state (gap 2).
 2. Tally companies: the connector that serves them, the data scopes approved for them, one
    primary company, unique GUID and name per connector.
 3. Sync runs: the API's statuses including 'queued' (blocking 1), the request parameters
    (gap 4), who asked and when.
 4. Connector jobs: one per sync run, typed payloads written by the server only (gaps 3, 11).
 5. Payload batches: the uploaded normalised data, idempotent per job and batch number,
    with a purge date (gaps 10, 12).
 6. Ledger maps: Tally ledgers are listed even when unmapped; a mapping is suggested or
    confirmed; one customer may have several ledgers (decision 9, provisional).
 7. Voucher maps and snapshots: keyed on the Tally GUID and financial year, not the voucher
    number alone (blocking 5, bug 6). Snapshots keep history: a changed voucher supersedes
    the old row instead of overwriting it (decision 7).
 8. New snapshots: receipt allocations to bills, credit notes, outstanding bills (gap 8).
 9. Reconciliation results per run, and sync-error resolution.
10. Tally permissions (company-wide only) with draft grants.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: tuple[tuple[str, str], ...] = (
    (
        "tally.read",
        "View Tally sync status, ledger mappings, and imported invoices, receipts, "
        "credit notes and outstanding",
    ),
    ("tally.sync.request", "Request Tally synchronisation runs"),
    ("tally.mapping.manage", "Confirm or change Tally ledger mappings and resolve sync errors"),
    (
        "tally.connectors.manage",
        "Register Tally connectors and companies; rotate or revoke connector credentials",
    ),
)
_ALL = tuple(code for code, _ in PERMISSIONS)
# DRAFT grants, documented in docs/role-permission-matrix.md.
GRANTS: dict[str, tuple[str, ...]] = {
    "super_admin": _ALL,
    "finance": ("tally.read", "tally.sync.request", "tally.mapping.manage"),
    "executive": ("tally.read",),
    "auditor": ("tally.read",),
}

SCOPES = "'ledgers','sales_invoices','receipts','credit_notes','outstanding'"


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Connectors -----------------------------------------------------------------
    op.execute(
        """
        INSERT INTO integration.external_systems (system_code, system_name, system_type)
        VALUES ('TALLYPRIME', 'TallyPrime', 'accounting')
        ON CONFLICT (system_code) DO NOTHING;

        CREATE TABLE integration.tally_connectors (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            connector_name text NOT NULL UNIQUE,
            credential_hash text NOT NULL UNIQUE,
            previous_credential_hash text UNIQUE,
            previous_valid_until timestamptz,
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
            last_heartbeat_at timestamptz,
            last_status text CHECK (last_status IN ('online','degraded')),
            last_version text,
            reported_companies text[] NOT NULL DEFAULT '{}',
            diagnostics jsonb,
            created_by uuid NOT NULL REFERENCES core.employees(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            rotated_by uuid REFERENCES core.employees(id),
            rotated_at timestamptz,
            revoked_by uuid REFERENCES core.employees(id),
            revoked_at timestamptz,
            revoke_reason text,
            row_version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_tally_connectors_previous
                CHECK ((previous_credential_hash IS NULL) = (previous_valid_until IS NULL)),
            CONSTRAINT ck_tally_connectors_revoked
                CHECK ((status = 'revoked') = (revoked_at IS NOT NULL))
        );
        CREATE INDEX ix_tally_connectors_created_by ON integration.tally_connectors(created_by);
        CREATE INDEX ix_tally_connectors_rotated_by ON integration.tally_connectors(rotated_by);
        CREATE INDEX ix_tally_connectors_revoked_by ON integration.tally_connectors(revoked_by);
        CREATE TRIGGER trg_tally_connectors_touch_updated_at
            BEFORE UPDATE ON integration.tally_connectors
            FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
        """
    )

    # 2. Tally companies ---------------------------------------------------------------
    op.execute(
        f"""
        ALTER TABLE integration.tally_companies
            ADD COLUMN connector_id uuid REFERENCES integration.tally_connectors(id),
            ADD COLUMN allowed_scopes text[] NOT NULL DEFAULT ARRAY[{SCOPES}],
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_tally_companies_scopes
                CHECK (allowed_scopes <@ ARRAY[{SCOPES}]),
            ADD CONSTRAINT ck_tally_companies_fy
                CHECK (financial_year_start IS NULL OR financial_year_end IS NULL
                       OR financial_year_start < financial_year_end);
        CREATE INDEX ix_tally_companies_connector ON integration.tally_companies(connector_id);
        CREATE INDEX ix_tally_companies_created_by ON integration.tally_companies(created_by);
        CREATE UNIQUE INDEX uq_tally_companies_primary
            ON integration.tally_companies(is_primary) WHERE is_primary;
        CREATE UNIQUE INDEX uq_tally_companies_guid
            ON integration.tally_companies(tally_company_guid) WHERE tally_company_guid IS NOT NULL;
        CREATE UNIQUE INDEX uq_tally_companies_name
            ON integration.tally_companies(connector_id, lower(tally_company_name));
        """
    )

    # 3. Sync runs ---------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE integration.tally_sync_runs
            DROP CONSTRAINT tally_sync_runs_status_check,
            ALTER COLUMN status SET DEFAULT 'queued',
            ALTER COLUMN started_at DROP NOT NULL,
            ALTER COLUMN started_at DROP DEFAULT,
            ADD COLUMN requested_at timestamptz NOT NULL DEFAULT now(),
            ADD COLUMN requested_by uuid REFERENCES core.employees(id),
            ADD COLUMN data_scope text[] NOT NULL DEFAULT '{}',
            ADD COLUMN mode text NOT NULL DEFAULT 'incremental',
            ADD COLUMN from_date date,
            ADD COLUMN to_date date,
            ADD COLUMN records_rejected integer NOT NULL DEFAULT 0,
            ADD CONSTRAINT ck_tally_sync_runs_status
                CHECK (status IN ('queued','running','succeeded','partial','failed','cancelled')),
            ADD CONSTRAINT ck_tally_sync_runs_type
                CHECK (sync_type IN ('export_tally_data','test_connection')),
            ADD CONSTRAINT ck_tally_sync_runs_mode
                CHECK (mode IN ('incremental','full_reconciliation')),
            ADD CONSTRAINT ck_tally_sync_runs_dates
                CHECK (from_date IS NULL OR to_date IS NULL OR from_date <= to_date);
        CREATE INDEX ix_tally_sync_runs_requested_by ON integration.tally_sync_runs(requested_by);
        CREATE INDEX ix_tally_sync_runs_status ON integration.tally_sync_runs(status, requested_at);
        """
    )

    # 4. Connector jobs ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE integration.tally_connector_jobs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            connector_id uuid NOT NULL REFERENCES integration.tally_connectors(id),
            sync_run_id uuid NOT NULL UNIQUE REFERENCES integration.tally_sync_runs(id),
            tally_company_id uuid NOT NULL REFERENCES integration.tally_companies(id),
            job_type text NOT NULL CHECK (job_type IN ('export_tally_data','test_connection')),
            payload jsonb NOT NULL,
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','leased','completed','failed','cancelled')),
            attempts integer NOT NULL DEFAULT 0,
            leased_at timestamptz,
            lease_expires_at timestamptz,
            completed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_tally_jobs_lease
                CHECK (status <> 'leased' OR lease_expires_at IS NOT NULL)
        );
        CREATE INDEX ix_tally_jobs_queue
            ON integration.tally_connector_jobs(connector_id, status, created_at);
        CREATE INDEX ix_tally_jobs_company ON integration.tally_connector_jobs(tally_company_id);
        """
    )

    # 5. Payload batches -----------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE integration.tally_payload_batches (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            job_id uuid NOT NULL REFERENCES integration.tally_connector_jobs(id),
            sync_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            batch_no integer NOT NULL CHECK (batch_no >= 1),
            schema_version text NOT NULL,
            sha256 text NOT NULL,
            record_count integer NOT NULL CHECK (record_count >= 0),
            payload jsonb,
            received_at timestamptz NOT NULL DEFAULT now(),
            purge_after timestamptz NOT NULL,
            purged_at timestamptz,
            UNIQUE (job_id, batch_no)
        );
        CREATE INDEX ix_tally_batches_run ON integration.tally_payload_batches(sync_run_id);
        CREATE INDEX ix_tally_batches_purge
            ON integration.tally_payload_batches(purge_after) WHERE purged_at IS NULL;
        """
    )

    # 6. Ledger maps ------------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE integration.tally_ledger_maps
            DROP CONSTRAINT tally_ledger_maps_tally_company_id_organisation_id_key,
            DROP CONSTRAINT tally_ledger_maps_tally_company_id_tally_ledger_name_key,
            ALTER COLUMN organisation_id DROP NOT NULL,
            ADD COLUMN tally_guid text,
            ADD COLUMN parent_group text,
            ADD COLUMN gstin text,
            ADD COLUMN mapping_status text NOT NULL DEFAULT 'unmapped',
            ADD COLUMN suggested_organisation_id uuid REFERENCES core.organisations(id),
            ADD COLUMN suggestion_reason text,
            ADD COLUMN mapped_by uuid REFERENCES core.employees(id),
            ADD COLUMN mapped_at timestamptz,
            ADD COLUMN first_seen_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_tally_ledger_maps_status
                CHECK (mapping_status IN ('unmapped','suggested','confirmed','ignored')),
            ADD CONSTRAINT ck_tally_ledger_maps_confirmed
                CHECK ((mapping_status = 'confirmed') = (organisation_id IS NOT NULL)),
            ADD CONSTRAINT ck_tally_ledger_maps_suggested
                CHECK (mapping_status <> 'suggested' OR suggested_organisation_id IS NOT NULL);
        CREATE UNIQUE INDEX uq_tally_ledger_maps_guid
            ON integration.tally_ledger_maps(tally_company_id, tally_guid)
            WHERE tally_guid IS NOT NULL;
        CREATE INDEX ix_tally_ledger_maps_name
            ON integration.tally_ledger_maps(tally_company_id, tally_ledger_name);
        CREATE INDEX ix_tally_ledger_maps_suggested
            ON integration.tally_ledger_maps(suggested_organisation_id);
        CREATE INDEX ix_tally_ledger_maps_mapped_by ON integration.tally_ledger_maps(mapped_by);
        CREATE INDEX ix_tally_ledger_maps_status
            ON integration.tally_ledger_maps(tally_company_id, mapping_status);
        """
    )

    # 7. Voucher maps and snapshots keyed on GUID; history kept ----------------------------
    op.execute(
        """
        ALTER TABLE integration.tally_voucher_maps
            DROP CONSTRAINT tally_voucher_maps_tally_company_id_voucher_type_voucher_nu_key,
            ADD COLUMN tally_guid text,
            ADD COLUMN financial_year text;
        CREATE UNIQUE INDEX uq_tally_voucher_maps_guid
            ON integration.tally_voucher_maps(tally_company_id, tally_guid)
            WHERE tally_guid IS NOT NULL;
        CREATE UNIQUE INDEX uq_tally_voucher_maps_number
            ON integration.tally_voucher_maps(tally_company_id, voucher_type, financial_year,
                                              voucher_number);

        ALTER TABLE finance.invoice_snapshots
            DROP CONSTRAINT invoice_snapshots_tally_company_id_invoice_number_invoice_d_key,
            ADD COLUMN tally_guid text NOT NULL,
            ADD COLUMN voucher_type text NOT NULL,
            ADD COLUMN financial_year text NOT NULL,
            ADD COLUMN party_ledger_guid text,
            ADD COLUMN party_ledger_name text NOT NULL,
            ADD COLUMN reference text,
            ADD COLUMN is_cancelled boolean NOT NULL DEFAULT false,
            ADD COLUMN content_hash text NOT NULL,
            ADD COLUMN source_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            ADD COLUMN superseded_at timestamptz,
            ALTER COLUMN invoice_date SET NOT NULL;
        CREATE UNIQUE INDEX uq_invoice_snapshots_current
            ON finance.invoice_snapshots(tally_company_id, tally_guid) WHERE superseded_at IS NULL;
        CREATE INDEX ix_invoice_snapshots_number
            ON finance.invoice_snapshots(tally_company_id, invoice_number);
        CREATE INDEX ix_invoice_snapshots_run ON finance.invoice_snapshots(source_run_id);
        CREATE INDEX ix_invoice_snapshots_ledger
            ON finance.invoice_snapshots(tally_company_id, party_ledger_guid);

        ALTER TABLE finance.receipt_snapshots
            DROP CONSTRAINT receipt_snapshots_tally_company_id_voucher_type_voucher_num_key,
            ADD COLUMN tally_guid text NOT NULL,
            ADD COLUMN financial_year text NOT NULL,
            ADD COLUMN party_ledger_guid text,
            ADD COLUMN party_ledger_name text NOT NULL,
            ADD COLUMN is_cancelled boolean NOT NULL DEFAULT false,
            ADD COLUMN content_hash text NOT NULL,
            ADD COLUMN source_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            ADD COLUMN superseded_at timestamptz,
            ALTER COLUMN voucher_date SET NOT NULL;
        CREATE UNIQUE INDEX uq_receipt_snapshots_current
            ON finance.receipt_snapshots(tally_company_id, tally_guid) WHERE superseded_at IS NULL;
        CREATE INDEX ix_receipt_snapshots_run ON finance.receipt_snapshots(source_run_id);
        CREATE INDEX ix_receipt_snapshots_ledger
            ON finance.receipt_snapshots(tally_company_id, party_ledger_guid);
        """
    )

    # 8. Receipt allocations, credit notes, outstanding ----------------------------------
    op.execute(
        """
        CREATE TABLE finance.receipt_allocations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            receipt_snapshot_id uuid NOT NULL
                REFERENCES finance.receipt_snapshots(id) ON DELETE CASCADE,
            bill_reference text NOT NULL,
            amount numeric(18,2) NOT NULL
        );
        CREATE INDEX ix_receipt_allocations_receipt
            ON finance.receipt_allocations(receipt_snapshot_id);

        CREATE TABLE finance.credit_note_snapshots (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tally_company_id uuid NOT NULL REFERENCES integration.tally_companies(id),
            tally_guid text NOT NULL,
            voucher_type text NOT NULL,
            voucher_number text NOT NULL,
            voucher_date date NOT NULL,
            financial_year text NOT NULL,
            party_ledger_guid text,
            party_ledger_name text NOT NULL,
            organisation_id uuid REFERENCES core.organisations(id),
            amount numeric(18,2) NOT NULL,
            currency_code char(3) NOT NULL DEFAULT 'INR',
            against_bill_reference text,
            reference text,
            is_cancelled boolean NOT NULL DEFAULT false,
            content_hash text NOT NULL,
            source_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            snapshot_at timestamptz NOT NULL DEFAULT now(),
            superseded_at timestamptz
        );
        CREATE UNIQUE INDEX uq_credit_note_snapshots_current
            ON finance.credit_note_snapshots(tally_company_id, tally_guid)
            WHERE superseded_at IS NULL;
        CREATE INDEX ix_credit_note_snapshots_org ON finance.credit_note_snapshots(organisation_id);
        CREATE INDEX ix_credit_note_snapshots_run ON finance.credit_note_snapshots(source_run_id);
        CREATE INDEX ix_credit_note_snapshots_ledger
            ON finance.credit_note_snapshots(tally_company_id, party_ledger_guid);

        CREATE TABLE finance.outstanding_snapshots (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tally_company_id uuid NOT NULL REFERENCES integration.tally_companies(id),
            sync_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            as_of_date date NOT NULL,
            party_ledger_guid text NOT NULL,
            party_ledger_name text NOT NULL,
            organisation_id uuid REFERENCES core.organisations(id),
            bill_reference text NOT NULL,
            bill_date date,
            due_date date,
            original_amount numeric(18,2),
            pending_amount numeric(18,2) NOT NULL,
            currency_code char(3) NOT NULL DEFAULT 'INR',
            UNIQUE (sync_run_id, party_ledger_guid, bill_reference)
        );
        CREATE INDEX ix_outstanding_snapshots_company
            ON finance.outstanding_snapshots(tally_company_id, as_of_date);
        CREATE INDEX ix_outstanding_snapshots_org ON finance.outstanding_snapshots(organisation_id);
        CREATE INDEX ix_outstanding_snapshots_ledger
            ON finance.outstanding_snapshots(tally_company_id, party_ledger_guid);
        """
    )

    # 9. Reconciliation results and error resolution --------------------------------------
    op.execute(
        """
        CREATE TABLE integration.tally_reconciliation_results (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            sync_run_id uuid NOT NULL REFERENCES integration.tally_sync_runs(id),
            record_type text NOT NULL,
            expected_count integer,
            actual_count integer NOT NULL,
            expected_amount numeric(18,2),
            actual_amount numeric(18,2),
            status text NOT NULL CHECK (status IN ('matched','mismatch','not_checked')),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (sync_run_id, record_type)
        );

        ALTER TABLE integration.tally_sync_errors
            ADD COLUMN severity text NOT NULL DEFAULT 'error'
                CHECK (severity IN ('error','warning')),
            ADD COLUMN resolved_by uuid REFERENCES core.employees(id),
            ADD COLUMN resolution_note text,
            ADD CONSTRAINT ck_tally_sync_errors_resolved
                CHECK ((resolved_at IS NULL) = (resolved_by IS NULL));
        CREATE INDEX ix_tally_sync_errors_resolved_by ON integration.tally_sync_errors(resolved_by);
        CREATE INDEX ix_tally_sync_errors_open
            ON integration.tally_sync_errors(occurred_at) WHERE resolved_at IS NULL;
        """
    )

    # 10. Permissions -------------------------------------------------------------------
    for code, description in PERMISSIONS:
        bind.execute(
            sa.text(
                "INSERT INTO security.permissions (code, description) "
                "VALUES (:code, :description) ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "description": description},
        )
    for role, permissions in GRANTS.items():
        for permission in permissions:
            bind.execute(
                sa.text(
                    "INSERT INTO security.role_permissions (role_id, permission_id) "
                    "SELECT r.id, p.id FROM security.roles r, security.permissions p "
                    "WHERE r.code = :role AND p.code = :permission ON CONFLICT DO NOTHING"
                ),
                {"role": role, "permission": permission},
            )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM security.permissions WHERE code = ANY(:codes)"),
        {"codes": list(_ALL)},
    )
    op.execute(
        """
        DROP INDEX integration.ix_tally_sync_errors_open;
        DROP INDEX integration.ix_tally_sync_errors_resolved_by;
        ALTER TABLE integration.tally_sync_errors
            DROP CONSTRAINT ck_tally_sync_errors_resolved,
            DROP COLUMN severity, DROP COLUMN resolved_by, DROP COLUMN resolution_note;
        DROP TABLE integration.tally_reconciliation_results;

        DROP TABLE finance.outstanding_snapshots;
        DROP TABLE finance.credit_note_snapshots;
        DROP TABLE finance.receipt_allocations;

        -- Snapshots imported under the GUID keys cannot be represented in the old shape.
        DELETE FROM finance.receipt_snapshots;
        DELETE FROM finance.invoice_snapshots;
        DROP INDEX finance.ix_receipt_snapshots_ledger;
        DROP INDEX finance.ix_receipt_snapshots_run;
        DROP INDEX finance.uq_receipt_snapshots_current;
        ALTER TABLE finance.receipt_snapshots
            ALTER COLUMN voucher_date DROP NOT NULL,
            DROP COLUMN tally_guid, DROP COLUMN financial_year, DROP COLUMN party_ledger_guid,
            DROP COLUMN party_ledger_name, DROP COLUMN is_cancelled, DROP COLUMN content_hash,
            DROP COLUMN source_run_id, DROP COLUMN superseded_at,
            ADD CONSTRAINT receipt_snapshots_tally_company_id_voucher_type_voucher_num_key
                UNIQUE (tally_company_id, voucher_type, voucher_number);
        DROP INDEX finance.ix_invoice_snapshots_ledger;
        DROP INDEX finance.ix_invoice_snapshots_run;
        DROP INDEX finance.ix_invoice_snapshots_number;
        DROP INDEX finance.uq_invoice_snapshots_current;
        ALTER TABLE finance.invoice_snapshots
            ALTER COLUMN invoice_date DROP NOT NULL,
            DROP COLUMN tally_guid, DROP COLUMN voucher_type, DROP COLUMN financial_year,
            DROP COLUMN party_ledger_guid, DROP COLUMN party_ledger_name, DROP COLUMN reference,
            DROP COLUMN is_cancelled, DROP COLUMN content_hash, DROP COLUMN source_run_id,
            DROP COLUMN superseded_at,
            ADD CONSTRAINT invoice_snapshots_tally_company_id_invoice_number_invoice_d_key
                UNIQUE (tally_company_id, invoice_number, invoice_date);

        DROP INDEX integration.uq_tally_voucher_maps_number;
        DROP INDEX integration.uq_tally_voucher_maps_guid;
        ALTER TABLE integration.tally_voucher_maps
            DROP COLUMN tally_guid, DROP COLUMN financial_year,
            ADD CONSTRAINT tally_voucher_maps_tally_company_id_voucher_type_voucher_nu_key
                UNIQUE (tally_company_id, voucher_type, voucher_number);

        DELETE FROM integration.tally_ledger_maps WHERE organisation_id IS NULL;
        DROP INDEX integration.ix_tally_ledger_maps_status;
        DROP INDEX integration.ix_tally_ledger_maps_mapped_by;
        DROP INDEX integration.ix_tally_ledger_maps_suggested;
        DROP INDEX integration.ix_tally_ledger_maps_name;
        DROP INDEX integration.uq_tally_ledger_maps_guid;
        ALTER TABLE integration.tally_ledger_maps
            DROP CONSTRAINT ck_tally_ledger_maps_status,
            DROP CONSTRAINT ck_tally_ledger_maps_confirmed,
            DROP CONSTRAINT ck_tally_ledger_maps_suggested,
            DROP COLUMN tally_guid, DROP COLUMN parent_group, DROP COLUMN gstin,
            DROP COLUMN mapping_status, DROP COLUMN suggested_organisation_id,
            DROP COLUMN suggestion_reason, DROP COLUMN mapped_by, DROP COLUMN mapped_at,
            DROP COLUMN first_seen_at,
            ALTER COLUMN organisation_id SET NOT NULL,
            ADD CONSTRAINT tally_ledger_maps_tally_company_id_organisation_id_key
                UNIQUE (tally_company_id, organisation_id),
            ADD CONSTRAINT tally_ledger_maps_tally_company_id_tally_ledger_name_key
                UNIQUE (tally_company_id, tally_ledger_name);

        DROP TABLE integration.tally_payload_batches;
        DROP TABLE integration.tally_connector_jobs;

        DELETE FROM integration.tally_sync_errors;
        DELETE FROM integration.tally_sync_runs;
        DROP INDEX integration.ix_tally_sync_runs_status;
        DROP INDEX integration.ix_tally_sync_runs_requested_by;
        ALTER TABLE integration.tally_sync_runs
            DROP CONSTRAINT ck_tally_sync_runs_status,
            DROP CONSTRAINT ck_tally_sync_runs_type,
            DROP CONSTRAINT ck_tally_sync_runs_mode,
            DROP CONSTRAINT ck_tally_sync_runs_dates,
            DROP COLUMN requested_at, DROP COLUMN requested_by, DROP COLUMN data_scope,
            DROP COLUMN mode, DROP COLUMN from_date, DROP COLUMN to_date,
            DROP COLUMN records_rejected,
            ALTER COLUMN started_at SET DEFAULT now(),
            ALTER COLUMN started_at SET NOT NULL,
            ALTER COLUMN status SET DEFAULT 'running',
            ADD CONSTRAINT tally_sync_runs_status_check
                CHECK (status IN ('running','success','partial','failed'));

        DROP INDEX integration.uq_tally_companies_name;
        DROP INDEX integration.uq_tally_companies_guid;
        DROP INDEX integration.uq_tally_companies_primary;
        DROP INDEX integration.ix_tally_companies_created_by;
        DROP INDEX integration.ix_tally_companies_connector;
        ALTER TABLE integration.tally_companies
            DROP CONSTRAINT ck_tally_companies_scopes,
            DROP CONSTRAINT ck_tally_companies_fy,
            DROP COLUMN connector_id, DROP COLUMN allowed_scopes,
            DROP COLUMN created_by, DROP COLUMN created_at;

        DROP TABLE integration.tally_connectors;
        """
    )
