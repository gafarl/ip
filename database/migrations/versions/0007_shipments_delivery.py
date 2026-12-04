"""Shipments, customer delivery confirmation, proof of delivery and claims (phase 4b).

Decisions D9 to D12 are not yet answered by GBO; this migration applies the documented
safe defaults (docs/decisions/0008-delivery-provisional-rules.md):
  D9  one shipment per dispatch (enforced while the shipment is not cancelled).
  D10 the confirmation link goes by WhatsApp only, no OTP, 72-hour expiry.
  D11 WhatsApp sits behind a provider adapter; development uses a log-only fake.
  D12 claims record the decision only; credit notes stay in TallyPrime.

Changes (spec review section 4.6 and 4.7):
 1. Files: purpose, upload state, scan status, related record; no 'public' classification.
 2. Shipments: transport details from the API, separate transport / confirmation / POD
    status, closing; shipment lines copied from the dispatch with line numbers.
 3. Tracking events and logistics issues: the API vocabularies.
 4. Confirmation tokens: who issued them, revocation reason, one live token per shipment.
 5. Delivery confirmations: confirmer, receipt status and condition, the token consumed.
 6. Proof of delivery: references a stored file; API document types; not self-verified.
 7. Claims: API types and statuses, decision and settlement fields, history, evidence.
 8. Notifications: template language, payload, the token they carry, who queued them.
 9. Contacts: WhatsApp opt-in (no message is queued without it).
10. Delivery permissions with draft grants.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: tuple[tuple[str, str], ...] = (
    (
        "logistics.shipments.read",
        "View shipments, tracking, delivery confirmations, proof of delivery and claims",
    ),
    (
        "logistics.shipments.manage",
        "Register shipments, record tracking and issues, close or cancel shipments",
    ),
    (
        "logistics.customer.notify",
        "Send WhatsApp dispatch updates and delivery-confirmation links to customers",
    ),
    ("logistics.pod.manage", "Upload proof of delivery"),
    ("logistics.pod.verify", "Verify or reject proof of delivery"),
    ("logistics.claims.raise", "Raise delivery claims and add evidence"),
    ("logistics.claims.decide", "Review, approve, reject, settle and close delivery claims"),
)

_ALL = tuple(code for code, _ in PERMISSIONS)
_READ = ("logistics.shipments.read",)
# Existing module permission newly granted: finance decides claims and verifies POD.
MODULE_GRANTS: dict[str, tuple[str, ...]] = {"finance": ("logistics.view",)}
# DRAFT grants, documented in docs/role-permission-matrix.md.
GRANTS: dict[str, tuple[str, ...]] = {
    "super_admin": _ALL,
    "executive": _READ,
    "auditor": _READ,
    "finance": (*_READ, "logistics.pod.verify", "logistics.claims.decide"),
    "sales_manager": (
        *_READ,
        "logistics.customer.notify",
        "logistics.pod.verify",
        "logistics.claims.raise",
        "logistics.claims.decide",
    ),
    "sales_executive": _READ,
    "export_manager": (*_READ, "logistics.claims.raise"),
    "dispatch_logistics": (
        *_READ,
        "logistics.shipments.manage",
        "logistics.customer.notify",
        "logistics.pod.manage",
        "logistics.claims.raise",
    ),
    "warehouse_operator": (*_READ, "logistics.pod.manage"),
}


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Files ------------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE core.file_objects
            DROP CONSTRAINT file_objects_access_classification_check,
            ADD CONSTRAINT ck_file_objects_access
                CHECK (access_classification IN ('internal','confidential','restricted')),
            ADD COLUMN purpose text NOT NULL DEFAULT 'other'
                CHECK (purpose IN ('pod','claim_evidence','agronomy_photo','product_document',
                                   'export_document','other')),
            ADD COLUMN status text NOT NULL DEFAULT 'pending_upload'
                CHECK (status IN ('pending_upload','uploaded','rejected')),
            ADD COLUMN scan_status text NOT NULL DEFAULT 'not_scanned'
                CHECK (scan_status IN ('not_scanned','clean','infected','failed')),
            ADD COLUMN storage_backend text NOT NULL DEFAULT 'local',
            ADD COLUMN declared_size_bytes bigint CHECK (declared_size_bytes > 0),
            ADD COLUMN upload_expires_at timestamptz,
            ADD COLUMN related_entity_type text,
            ADD COLUMN related_entity_id uuid,
            ADD CONSTRAINT ck_file_objects_uploaded
                CHECK (status <> 'uploaded'
                       OR (checksum_sha256 IS NOT NULL AND file_size_bytes IS NOT NULL));
        CREATE INDEX ix_file_objects_related
            ON core.file_objects(related_entity_type, related_entity_id);
        """
    )

    # 2. Shipments --------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.shipments
            DROP CONSTRAINT shipments_status_check,
            ADD COLUMN transporter_name text,
            ADD COLUMN vehicle_number text,
            ADD COLUMN driver_phone text,
            ADD COLUMN tracking_reference text,
            ADD COLUMN notes text,
            ADD COLUMN confirmation_status text NOT NULL DEFAULT 'not_requested'
                CHECK (confirmation_status IN ('not_requested','requested','confirmed',
                                               'discrepancy','not_received')),
            ADD COLUMN pod_status text NOT NULL DEFAULT 'missing'
                CHECK (pod_status IN ('missing','pending','verified','rejected')),
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN closed_at timestamptz,
            ADD COLUMN closed_by uuid REFERENCES core.employees(id),
            ADD COLUMN close_note text,
            ADD COLUMN cancelled_at timestamptz,
            ADD COLUMN cancel_reason text;
        UPDATE logistics.shipments SET status = 'dispatched' WHERE status = 'planned';
        ALTER TABLE logistics.shipments
            ALTER COLUMN status SET DEFAULT 'dispatched',
            ADD CONSTRAINT ck_shipments_status
                CHECK (status IN ('dispatched','in_transit','delayed','exception',
                                  'out_for_delivery','delivered','returned','cancelled')),
            ADD CONSTRAINT ck_shipments_closed
                CHECK (closed_at IS NULL OR status IN ('delivered','returned'));
        CREATE UNIQUE INDEX uq_shipments_one_per_dispatch
            ON logistics.shipments(dispatch_id) WHERE status <> 'cancelled';
        CREATE INDEX ix_shipments_created_by ON logistics.shipments(created_by);
        CREATE INDEX ix_shipments_closed_by ON logistics.shipments(closed_by);
        CREATE INDEX ix_shipments_board ON logistics.shipments(created_at DESC)
            WHERE closed_at IS NULL AND status <> 'cancelled';

        ALTER TABLE logistics.shipment_items
            ADD COLUMN line_no integer,
            ADD COLUMN unit text;
        UPDATE logistics.shipment_items SET line_no = 1 WHERE line_no IS NULL;
        ALTER TABLE logistics.shipment_items
            ALTER COLUMN line_no SET NOT NULL,
            ADD CONSTRAINT uq_shipment_items_line UNIQUE (shipment_id, line_no),
            ADD CONSTRAINT ck_shipment_items_quantities CHECK (
                quantity_damaged >= 0 AND quantity_short >= 0
                AND (quantity_customer_confirmed IS NULL OR quantity_customer_confirmed >= 0)
            );
        """
    )

    # 3. Tracking events and issues ---------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.tracking_events
            ADD COLUMN recorded_at timestamptz NOT NULL DEFAULT now(),
            ADD CONSTRAINT ck_tracking_events_type CHECK (event_type IN (
                'booked','picked_up','in_transit','delayed','reached_hub',
                'out_for_delivery','delivered','exception','returned'));

        ALTER TABLE logistics.logistics_issues
            DROP CONSTRAINT logistics_issues_status_check,
            ADD CONSTRAINT ck_logistics_issues_status CHECK (status IN (
                'open','investigating','awaiting_customer','waiting_external','resolved','closed')),
            ADD CONSTRAINT ck_logistics_issues_type CHECK (issue_type IN (
                'delay','shortage','damage','wrong_goods','address_problem',
                'transporter_problem','freight_dispute','other')),
            ADD COLUMN reported_by uuid REFERENCES core.employees(id),
            ADD COLUMN affected_items jsonb NOT NULL DEFAULT '[]'::jsonb;
        CREATE INDEX ix_logistics_issues_reported_by ON logistics.logistics_issues(reported_by);
        """
    )

    # 4. Confirmation tokens (hash only; the raw token is never stored) ---------------
    op.execute(
        """
        ALTER TABLE logistics.customer_confirmation_tokens
            ADD COLUMN created_by uuid REFERENCES core.employees(id),
            ADD COLUMN channel text NOT NULL DEFAULT 'whatsapp'
                CHECK (channel IN ('whatsapp')),
            ADD COLUMN language text NOT NULL DEFAULT 'en' CHECK (language IN ('en','hi','gu')),
            ADD COLUMN revoke_reason text,
            ADD CONSTRAINT ck_tokens_expiry CHECK (expires_at > created_at);
        CREATE UNIQUE INDEX uq_confirmation_tokens_live
            ON logistics.customer_confirmation_tokens(shipment_id)
            WHERE used_at IS NULL AND revoked_at IS NULL;
        CREATE INDEX ix_confirmation_tokens_created_by
            ON logistics.customer_confirmation_tokens(created_by);
        """
    )

    # 5. Delivery confirmations -------------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.delivery_confirmations
            DROP CONSTRAINT delivery_confirmations_confirmation_status_check;
        ALTER TABLE logistics.delivery_confirmations
            RENAME COLUMN confirmation_status TO receipt_status;
        ALTER TABLE logistics.delivery_confirmations
            ADD CONSTRAINT ck_delivery_confirmations_receipt CHECK (receipt_status IN (
                'received_complete','received_with_discrepancy','not_received')),
            ADD COLUMN confirmer_name text NOT NULL,
            ADD COLUMN confirmer_phone text,
            ADD COLUMN received_at timestamptz,
            ADD COLUMN condition text
                CHECK (condition IN ('good','damaged','wet','tampered','unknown')),
            ADD COLUMN verification_method text NOT NULL
                CHECK (verification_method IN ('secure_token','otp','verified_whatsapp',
                                               'staff_recorded')),
            ADD COLUMN token_id uuid UNIQUE
                REFERENCES logistics.customer_confirmation_tokens(id),
            ADD COLUMN recorded_by uuid REFERENCES core.employees(id),
            ADD CONSTRAINT ck_delivery_confirmations_source CHECK (
                (verification_method = 'staff_recorded') = (recorded_by IS NOT NULL)
                AND (verification_method = 'secure_token') = (token_id IS NOT NULL));
        CREATE INDEX ix_delivery_confirmations_recorded_by
            ON logistics.delivery_confirmations(recorded_by);
        CREATE UNIQUE INDEX uq_delivery_confirmation_items_line
            ON logistics.delivery_confirmation_items(confirmation_id, shipment_item_id);
        """
    )

    # 6. Proof of delivery ------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.pod_documents
            DROP CONSTRAINT pod_documents_document_type_check,
            DROP COLUMN object_key,
            DROP COLUMN original_filename,
            DROP COLUMN mime_type,
            ADD COLUMN file_id uuid NOT NULL REFERENCES core.file_objects(id),
            ADD COLUMN captured_at timestamptz,
            ADD COLUMN notes text,
            ADD CONSTRAINT ck_pod_documents_type CHECK (document_type IN (
                'signed_pod','delivery_photo','lorry_receipt','eway_bill','other')),
            ADD CONSTRAINT ck_pod_documents_decision
                CHECK ((verification_status = 'pending') = (verified_at IS NULL)),
            ADD CONSTRAINT ck_pod_documents_not_self
                CHECK (verified_by IS DISTINCT FROM uploaded_by OR verified_by IS NULL),
            ADD CONSTRAINT ck_pod_documents_rejection
                CHECK (verification_status <> 'rejected' OR rejection_reason IS NOT NULL);
        CREATE UNIQUE INDEX uq_pod_documents_file ON logistics.pod_documents(file_id);
        """
    )

    # 7. Claims -----------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.delivery_claims
            DROP CONSTRAINT delivery_claims_claim_type_check,
            DROP CONSTRAINT delivery_claims_status_check;
        UPDATE logistics.delivery_claims SET status = 'open' WHERE status = 'reported';
        ALTER TABLE logistics.delivery_claims
            ALTER COLUMN status SET DEFAULT 'open',
            ADD CONSTRAINT ck_delivery_claims_type CHECK (claim_type IN (
                'shortage','damage','non_delivery','wrong_product','quality','freight',
                'rejection','other')),
            ADD CONSTRAINT ck_delivery_claims_status CHECK (status IN (
                'open','under_review','approved','rejected','settled','closed')),
            ADD COLUMN raised_by uuid REFERENCES core.employees(id),
            ADD COLUMN confirmation_id uuid REFERENCES logistics.delivery_confirmations(id),
            ADD COLUMN item_details jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN resolution_type text CHECK (resolution_type IN (
                'credit_note','replacement','refund','write_off','no_action')),
            ADD COLUMN approved_amount numeric(18,2) CHECK (approved_amount >= 0),
            ADD COLUMN decided_by uuid REFERENCES core.employees(id),
            ADD COLUMN decided_at timestamptz,
            ADD COLUMN decision_note text,
            ADD COLUMN settlement_reference text,
            ADD COLUMN settled_by uuid REFERENCES core.employees(id),
            ADD COLUMN settled_at timestamptz,
            ADD COLUMN close_note text,
            ADD CONSTRAINT ck_delivery_claims_amount CHECK (claimed_amount >= 0),
            ADD CONSTRAINT ck_delivery_claims_not_self
                CHECK (decided_by IS NULL OR decided_by IS DISTINCT FROM raised_by),
            ADD CONSTRAINT ck_delivery_claims_decided CHECK (
                status IN ('open','under_review') OR closed_at IS NOT NULL
                OR decided_at IS NOT NULL),
            ADD CONSTRAINT ck_delivery_claims_settled CHECK (
                (settled_at IS NULL OR status IN ('settled','closed'))
                AND (status <> 'settled' OR settlement_reference IS NOT NULL));
        CREATE INDEX ix_delivery_claims_raised_by ON logistics.delivery_claims(raised_by);
        CREATE INDEX ix_delivery_claims_decided_by ON logistics.delivery_claims(decided_by);
        CREATE INDEX ix_delivery_claims_settled_by ON logistics.delivery_claims(settled_by);
        CREATE INDEX ix_delivery_claims_confirmation
            ON logistics.delivery_claims(confirmation_id);
        CREATE INDEX ix_delivery_claims_status ON logistics.delivery_claims(status, created_at DESC);

        CREATE TABLE logistics.claim_status_history (
            id bigserial PRIMARY KEY,
            claim_id uuid NOT NULL REFERENCES logistics.delivery_claims(id) ON DELETE CASCADE,
            old_status text,
            new_status text NOT NULL,
            changed_by uuid REFERENCES core.employees(id),
            changed_at timestamptz NOT NULL DEFAULT now(),
            note text
        );
        CREATE INDEX ix_claim_status_history_claim
            ON logistics.claim_status_history(claim_id, changed_at);
        CREATE INDEX ix_claim_status_history_changed_by
            ON logistics.claim_status_history(changed_by);

        CREATE TABLE logistics.claim_evidence (
            claim_id uuid NOT NULL REFERENCES logistics.delivery_claims(id) ON DELETE CASCADE,
            file_id uuid NOT NULL REFERENCES core.file_objects(id),
            added_by uuid REFERENCES core.employees(id),
            added_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (claim_id, file_id)
        );
        CREATE UNIQUE INDEX uq_claim_evidence_file ON logistics.claim_evidence(file_id);
        CREATE INDEX ix_claim_evidence_added_by ON logistics.claim_evidence(added_by);
        """
    )

    # 8. Notifications ----------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE logistics.notification_events
            ADD COLUMN language text NOT NULL DEFAULT 'en' CHECK (language IN ('en','hi','gu')),
            ADD COLUMN payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN confirmation_token_id uuid
                REFERENCES logistics.customer_confirmation_tokens(id),
            ADD COLUMN provider text,
            ADD COLUMN created_by uuid REFERENCES core.employees(id);
        CREATE INDEX ix_notification_events_token
            ON logistics.notification_events(confirmation_token_id);
        CREATE INDEX ix_notification_events_created_by
            ON logistics.notification_events(created_by);
        CREATE INDEX ix_notification_events_provider_id
            ON logistics.notification_events(provider_message_id);
        """
    )

    # 9. WhatsApp opt-in on contacts --------------------------------------------------
    op.execute(
        """
        ALTER TABLE core.contacts
            ADD COLUMN whatsapp_opt_in_at timestamptz,
            ADD COLUMN whatsapp_opt_in_by uuid REFERENCES core.employees(id),
            ADD COLUMN whatsapp_opt_in_source text,
            ADD CONSTRAINT ck_contacts_opt_in_number
                CHECK (whatsapp_opt_in_at IS NULL OR whatsapp_phone IS NOT NULL);
        CREATE INDEX ix_contacts_whatsapp_opt_in_by ON core.contacts(whatsapp_opt_in_by);
        """
    )

    # 10. Permissions -----------------------------------------------------------------
    for code, description in PERMISSIONS:
        bind.execute(
            sa.text(
                "INSERT INTO security.permissions (code, description) "
                "VALUES (:code, :description) ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "description": description},
        )
    for role, permissions in (*GRANTS.items(), *MODULE_GRANTS.items()):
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
    for role, permissions in MODULE_GRANTS.items():
        bind.execute(
            sa.text(
                "DELETE FROM security.role_permissions rp USING security.roles r, security.permissions p "
                "WHERE rp.role_id = r.id AND rp.permission_id = p.id "
                "AND r.code = :role AND p.code = ANY(:codes)"
            ),
            {"role": role, "codes": list(permissions)},
        )
    bind.execute(
        sa.text("DELETE FROM security.permissions WHERE code = ANY(:codes)"),
        {"codes": list(_ALL)},
    )
    op.execute(
        """
        DROP INDEX core.ix_contacts_whatsapp_opt_in_by;
        ALTER TABLE core.contacts
            DROP CONSTRAINT ck_contacts_opt_in_number,
            DROP COLUMN whatsapp_opt_in_at, DROP COLUMN whatsapp_opt_in_by,
            DROP COLUMN whatsapp_opt_in_source;

        DROP INDEX logistics.ix_notification_events_provider_id;
        DROP INDEX logistics.ix_notification_events_created_by;
        DROP INDEX logistics.ix_notification_events_token;
        ALTER TABLE logistics.notification_events
            DROP COLUMN language, DROP COLUMN payload, DROP COLUMN confirmation_token_id,
            DROP COLUMN provider, DROP COLUMN created_by;

        DROP TABLE logistics.claim_evidence;
        DROP TABLE logistics.claim_status_history;
        DROP INDEX logistics.ix_delivery_claims_status;
        DROP INDEX logistics.ix_delivery_claims_confirmation;
        DROP INDEX logistics.ix_delivery_claims_settled_by;
        DROP INDEX logistics.ix_delivery_claims_decided_by;
        DROP INDEX logistics.ix_delivery_claims_raised_by;
        ALTER TABLE logistics.delivery_claims
            DROP CONSTRAINT ck_delivery_claims_settled,
            DROP CONSTRAINT ck_delivery_claims_decided,
            DROP CONSTRAINT ck_delivery_claims_not_self,
            DROP CONSTRAINT ck_delivery_claims_amount,
            DROP CONSTRAINT ck_delivery_claims_status,
            DROP CONSTRAINT ck_delivery_claims_type,
            DROP COLUMN raised_by, DROP COLUMN confirmation_id, DROP COLUMN item_details,
            DROP COLUMN resolution_type, DROP COLUMN approved_amount, DROP COLUMN decided_by,
            DROP COLUMN decided_at, DROP COLUMN decision_note, DROP COLUMN settlement_reference,
            DROP COLUMN settled_by, DROP COLUMN settled_at, DROP COLUMN close_note;
        UPDATE logistics.delivery_claims SET status = 'reported'
            WHERE status IN ('open','under_review');
        UPDATE logistics.delivery_claims SET status = 'closed' WHERE status = 'settled';
        ALTER TABLE logistics.delivery_claims
            ALTER COLUMN status SET DEFAULT 'reported',
            ADD CONSTRAINT delivery_claims_status_check CHECK (status IN (
                'reported','evidence_pending','investigating','awaiting_transporter',
                'resolution_proposed','approved','rejected','closed')),
            ADD CONSTRAINT delivery_claims_claim_type_check CHECK (claim_type IN (
                'shortage','damage','wrong_product','non_delivery','rejection','other'));

        DROP INDEX logistics.uq_pod_documents_file;
        DELETE FROM logistics.pod_documents;
        ALTER TABLE logistics.pod_documents
            DROP CONSTRAINT ck_pod_documents_rejection,
            DROP CONSTRAINT ck_pod_documents_not_self,
            DROP CONSTRAINT ck_pod_documents_decision,
            DROP CONSTRAINT ck_pod_documents_type,
            DROP COLUMN file_id, DROP COLUMN captured_at, DROP COLUMN notes,
            ADD COLUMN object_key text NOT NULL,
            ADD COLUMN original_filename text,
            ADD COLUMN mime_type text,
            ADD CONSTRAINT pod_documents_document_type_check CHECK (document_type IN (
                'signed_lr','delivery_challan','e_pod','photo','customer_acknowledgement',
                'other'));

        DROP INDEX logistics.uq_delivery_confirmation_items_line;
        DROP INDEX logistics.ix_delivery_confirmations_recorded_by;
        DELETE FROM logistics.delivery_confirmations;
        ALTER TABLE logistics.delivery_confirmations
            DROP CONSTRAINT ck_delivery_confirmations_source,
            DROP CONSTRAINT ck_delivery_confirmations_receipt,
            DROP COLUMN confirmer_name, DROP COLUMN confirmer_phone, DROP COLUMN received_at,
            DROP COLUMN condition, DROP COLUMN verification_method, DROP COLUMN token_id,
            DROP COLUMN recorded_by;
        ALTER TABLE logistics.delivery_confirmations
            RENAME COLUMN receipt_status TO confirmation_status;
        ALTER TABLE logistics.delivery_confirmations
            ADD CONSTRAINT delivery_confirmations_confirmation_status_check CHECK (
                confirmation_status IN ('complete','partial','damaged','wrong_goods',
                                        'not_received','rejected','other'));

        DROP INDEX logistics.ix_confirmation_tokens_created_by;
        DROP INDEX logistics.uq_confirmation_tokens_live;
        ALTER TABLE logistics.customer_confirmation_tokens
            DROP CONSTRAINT ck_tokens_expiry,
            DROP COLUMN created_by, DROP COLUMN channel, DROP COLUMN language,
            DROP COLUMN revoke_reason;

        DROP INDEX logistics.ix_logistics_issues_reported_by;
        ALTER TABLE logistics.logistics_issues
            DROP CONSTRAINT ck_logistics_issues_type,
            DROP CONSTRAINT ck_logistics_issues_status,
            DROP COLUMN reported_by, DROP COLUMN affected_items;
        UPDATE logistics.logistics_issues SET status = 'waiting_external'
            WHERE status = 'awaiting_customer';
        ALTER TABLE logistics.logistics_issues
            ADD CONSTRAINT logistics_issues_status_check CHECK (status IN (
                'open','investigating','waiting_external','resolved','closed'));
        ALTER TABLE logistics.tracking_events
            DROP CONSTRAINT ck_tracking_events_type, DROP COLUMN recorded_at;

        ALTER TABLE logistics.shipment_items
            DROP CONSTRAINT ck_shipment_items_quantities,
            DROP CONSTRAINT uq_shipment_items_line,
            DROP COLUMN line_no, DROP COLUMN unit;
        DROP INDEX logistics.ix_shipments_board;
        DROP INDEX logistics.ix_shipments_closed_by;
        DROP INDEX logistics.ix_shipments_created_by;
        DROP INDEX logistics.uq_shipments_one_per_dispatch;
        ALTER TABLE logistics.shipments
            DROP CONSTRAINT ck_shipments_closed,
            DROP CONSTRAINT ck_shipments_status,
            DROP COLUMN transporter_name, DROP COLUMN vehicle_number, DROP COLUMN driver_phone,
            DROP COLUMN tracking_reference, DROP COLUMN notes, DROP COLUMN confirmation_status,
            DROP COLUMN pod_status, DROP COLUMN created_by, DROP COLUMN closed_at,
            DROP COLUMN closed_by, DROP COLUMN close_note, DROP COLUMN cancelled_at,
            DROP COLUMN cancel_reason,
            ALTER COLUMN status SET DEFAULT 'planned',
            ADD CONSTRAINT shipments_status_check CHECK (status IN (
                'planned','dispatched','in_transit','delayed','exception','out_for_delivery',
                'delivered_confirmation_pending','customer_confirmed','pod_pending',
                'pod_verified','partially_delivered','claim_open','closed','returned',
                'cancelled'));

        DROP INDEX core.ix_file_objects_related;
        ALTER TABLE core.file_objects
            DROP CONSTRAINT ck_file_objects_uploaded,
            DROP CONSTRAINT ck_file_objects_access,
            DROP COLUMN purpose, DROP COLUMN status, DROP COLUMN scan_status,
            DROP COLUMN storage_backend, DROP COLUMN declared_size_bytes,
            DROP COLUMN upload_expires_at, DROP COLUMN related_entity_type,
            DROP COLUMN related_entity_id,
            ADD CONSTRAINT file_objects_access_classification_check CHECK (
                access_classification IN ('public','internal','confidential','restricted'));
        """
    )
