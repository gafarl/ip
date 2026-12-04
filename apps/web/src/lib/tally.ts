// TallyPrime integration (phase 5, ADR 0009). TallyPrime stays the book of record:
// everything shown here is a read-only snapshot of it, and the parsing is provisional until
// GBO's real installation has been inspected (D13).

import type { PageMeta } from "@/lib/api";
import type { Money } from "@/lib/sales";

export type RecordType = "ledgers" | "sales_invoices" | "receipts" | "credit_notes" | "outstanding";
export const RECORD_TYPES: RecordType[] = ["ledgers", "sales_invoices", "receipts", "credit_notes", "outstanding"];
export const SCOPE_LABELS: Record<string, string> = {
  ledgers: "Ledgers",
  sales_invoices: "Sales invoices",
  receipts: "Receipts",
  credit_notes: "Credit notes",
  outstanding: "Outstanding bills",
};

export type Ref = { id: string; full_name: string; employee_code?: string };
export type OrgRef = { id: string; name: string; gstin?: string };

export type ConnectorHealth = "online" | "degraded" | "stale" | "never_seen" | "revoked";
export type Connector = {
  id: string;
  connector_name: string;
  status: "active" | "revoked";
  health: ConnectorHealth;
  last_heartbeat_at?: string;
  last_version?: string;
  reported_companies: string[];
  previous_credential_valid_until?: string;
  created_at: string;
  created_by?: Ref;
  rotated_at?: string;
  revoked_at?: string;
  revoke_reason?: string;
  version: number;
};
export type ConnectorCredential = { connector: Connector; credential: string; notice: string };

export type Company = {
  id: string;
  tally_company_name: string;
  tally_company_guid?: string;
  connector_id?: string;
  connector_name?: string;
  financial_year_start?: string;
  financial_year_end?: string;
  is_primary: boolean;
  is_active: boolean;
  allowed_scopes: RecordType[];
  last_successful_sync_at?: string;
  version: number;
};

export type RunStatus = "queued" | "running" | "succeeded" | "partial" | "failed" | "cancelled";
export type Reconciliation = {
  record_type: string;
  expected_count?: number;
  actual_count: number;
  expected_amount?: string;
  actual_amount?: string;
  status: "matched" | "mismatch" | "not_checked";
};
export type SyncRun = {
  id: string;
  tally_company_id: string;
  tally_company_name: string;
  sync_type: "export_tally_data" | "test_connection";
  status: RunStatus;
  data_scope: RecordType[];
  mode: "incremental" | "full_reconciliation";
  from_date?: string;
  to_date?: string;
  requested_at: string;
  requested_by?: Ref;
  started_at?: string;
  completed_at?: string;
  records_read: number;
  records_created: number;
  records_updated: number;
  records_rejected: number;
  error_count: number;
  open_error_count: number;
  error_summary?: string;
  job_status?: string;
  reconciliation?: Reconciliation[];
  batches?: { batch_no: number; record_type?: string; record_count: number; received_at: string; purged: boolean }[];
};

export type SyncError = {
  id: string;
  sync_run_id: string;
  record_type?: string;
  external_record_key?: string;
  error_code?: string;
  error_message: string;
  severity: "error" | "warning";
  occurred_at: string;
  resolved_at?: string;
  resolved_by?: Ref;
  resolution_note?: string;
};

export type MappingStatus = "unmapped" | "suggested" | "confirmed" | "ignored";
export type LedgerMap = {
  id: string;
  tally_company_id: string;
  tally_guid?: string;
  tally_ledger_name: string;
  parent_group?: string;
  gstin?: string;
  mapping_status: MappingStatus;
  organisation?: OrgRef;
  suggested_organisation?: OrgRef;
  suggestion_reason?: string;
  mapped_by?: Ref;
  mapped_at?: string;
  last_synced_at?: string;
  version: number;
};

type Voucher = {
  id: string;
  tally_company_id: string;
  tally_guid: string;
  voucher_type: string;
  financial_year: string;
  party_ledger_name: string;
  organisation?: OrgRef;
  amount: Money;
  is_cancelled: boolean;
  snapshot_at: string;
};
export type Invoice = Voucher & { invoice_number: string; invoice_date: string; due_date?: string; reference?: string; source_run_id: string };
export type Receipt = Voucher & { voucher_number: string; voucher_date: string; allocations: { bill_reference: string; amount: Money }[] };
export type CreditNote = Voucher & { voucher_number: string; voucher_date: string; against_bill_reference?: string; reference?: string };

export type OutstandingBill = {
  party_ledger_name: string;
  organisation?: OrgRef;
  bill_reference: string;
  bill_date?: string;
  due_date?: string;
  days_overdue?: number;
  original_amount?: Money;
  pending_amount: Money;
};
export type OutstandingPage = {
  as_of_date?: string;
  sync_run_id?: string;
  total_pending: Money;
  provisional: boolean;
  items: OutstandingBill[];
  meta: PageMeta;
};

export type DispatchMatch = "matched" | "no_invoice_reference" | "not_in_tally" | "cancelled_in_tally" | "customer_mismatch";
export type DispatchInvoiceRow = {
  dispatch_id: string;
  dispatch_number: string;
  dispatched_at?: string;
  order_number: string;
  customer: OrgRef;
  invoice_reference?: string;
  match: DispatchMatch;
  invoice?: Invoice;
};
export type DispatchInvoicePage = { provisional: boolean; counts: Partial<Record<DispatchMatch, number>>; items: DispatchInvoiceRow[]; meta: PageMeta };

// ---- labels and tones -----------------------------------------------------------------

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: "Waiting for connector",
  running: "Running",
  succeeded: "Succeeded",
  partial: "Partly imported",
  failed: "Failed",
  cancelled: "Cancelled",
};
export const HEALTH_LABELS: Record<ConnectorHealth, string> = {
  online: "Online",
  degraded: "Tally not answering",
  stale: "Not heard from",
  never_seen: "Never connected",
  revoked: "Revoked",
};
export const MAPPING_LABELS: Record<MappingStatus, string> = {
  unmapped: "Not mapped",
  suggested: "Suggested",
  confirmed: "Confirmed",
  ignored: "Not a customer",
};
export const MATCH_LABELS: Record<DispatchMatch, string> = {
  matched: "Matched",
  no_invoice_reference: "No invoice number",
  not_in_tally: "Not found in Tally",
  cancelled_in_tally: "Cancelled in Tally",
  customer_mismatch: "Different customer",
};
export const RECON_LABELS: Record<Reconciliation["status"], string> = {
  matched: "Matches",
  mismatch: "Does not match",
  not_checked: "No totals sent",
};

export type Tone = "badge-ok" | "badge-warn" | "badge-danger" | "";

export function tallyTone(status: string): Tone {
  if (["succeeded", "online", "confirmed", "matched"].includes(status)) return "badge-ok";
  if (["failed", "revoked", "mismatch", "not_in_tally", "cancelled_in_tally", "customer_mismatch", "degraded"].includes(status))
    return "badge-danger";
  if (["queued", "running", "partial", "stale", "never_seen", "suggested", "unmapped", "no_invoice_reference"].includes(status))
    return "badge-warn";
  return "";
}

/** How fresh a company's data is, from its last successful sync. */
export function freshness(lastSync: string | undefined, now: Date = new Date()): { tone: Tone; label: string } {
  if (!lastSync) return { tone: "badge-danger", label: "Never synced" };
  const hours = (now.getTime() - new Date(lastSync).getTime()) / 3_600_000;
  if (Number.isNaN(hours)) return { tone: "", label: "Unknown" };
  const ago = hours < 1 ? "under an hour ago" : hours < 48 ? `${Math.floor(hours)} h ago` : `${Math.floor(hours / 24)} days ago`;
  return { tone: hours <= 24 ? "badge-ok" : "badge-warn", label: `Synced ${ago}` };
}

export function canCancel(run: Pick<SyncRun, "status" | "job_status">): boolean {
  return (run.status === "queued" || run.status === "running") && run.job_status !== "completed" && run.job_status !== "failed";
}

/** Whether a run is still moving, so its page should refresh itself. */
export function isActive(run: Pick<SyncRun, "status">): boolean {
  return run.status === "queued" || run.status === "running";
}
