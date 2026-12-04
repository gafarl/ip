// Types and helpers for the phase-4a inventory and dispatch screens (ADR 0007).
// Quantities are decimal strings in the variant's sales unit; never do arithmetic for the API.

import type { EmployeeRef } from "@/lib/crm";
import type { TransportStatus } from "@/lib/delivery";
import type { Quantity } from "@/lib/sales";

export type Facility = { id: string; code: string; name: string; facility_type: string; active: boolean; version: number };

export type BatchStatus = "pending" | "released" | "quarantined" | "rejected";

export type Batch = {
  id: string;
  batch_number: string;
  product_id: string;
  product_name: string;
  sku: string;
  manufacturing_facility_id?: string;
  manufacture_date?: string;
  expiry_date?: string;
  status: BatchStatus;
  expired: boolean;
  notes?: string;
  quality_decided_by?: EmployeeRef;
  quality_decided_at?: string;
  quality_note?: string;
  created_at: string;
  version: number;
};

export type BatchStock = {
  batch_id?: string;
  batch_number?: string;
  status?: BatchStatus;
  expiry_date?: string;
  expired: boolean;
  on_hand: Quantity;
  reserved: Quantity;
  available: Quantity;
};

export type StockRow = {
  facility_id: string;
  facility_name: string;
  product_id: string;
  product_name: string;
  variant_id: string;
  variant_name: string;
  sku: string;
  on_hand: Quantity;
  reserved: Quantity;
  available: Quantity;
  batches: BatchStock[];
};

export type Availability = {
  product_id: string;
  variant_id: string;
  facility_id?: string;
  on_hand: Quantity;
  reserved: Quantity;
  available: Quantity;
  as_of: string;
  batches: BatchStock[];
};

export type MovementType =
  | "receipt"
  | "production_output"
  | "production_consumption"
  | "dispatch"
  | "transfer_in"
  | "transfer_out"
  | "adjustment_in"
  | "adjustment_out"
  | "return_in";

export type Movement = {
  id: string;
  facility_id: string;
  facility_name: string;
  product_id: string;
  variant_id?: string;
  sku?: string;
  variant_name?: string;
  batch_id?: string;
  batch_number?: string;
  movement_type: MovementType;
  direction: "in" | "out";
  quantity: Quantity;
  reference_type?: string;
  reference_id?: string;
  reference_number?: string;
  notes?: string;
  recorded_at: string;
  created_by?: EmployeeRef;
};

export type AdjustmentStatus = "pending" | "approved" | "rejected" | "cancelled";

export type Adjustment = {
  id: string;
  adjustment_number: string;
  facility_id: string;
  facility_name: string;
  product_id: string;
  variant_id: string;
  sku: string;
  product_name: string;
  variant_name: string;
  batch_id?: string;
  batch_number?: string;
  direction: "in" | "out";
  quantity: Quantity;
  reason: string;
  status: AdjustmentStatus;
  requested_by?: EmployeeRef;
  requested_at: string;
  decided_by?: EmployeeRef;
  decided_at?: string;
  decision_note?: string;
  movement_id?: string;
  version: number;
};

export type DispatchStatus = "planned" | "picking" | "packed" | "ready" | "dispatched" | "cancelled";
export type DispatchStep = Exclude<DispatchStatus, "planned" | "cancelled">;

export type DispatchLine = {
  id: string;
  line_no: number;
  order_item_id: string;
  product_id: string;
  variant_id: string;
  sku: string;
  description?: string;
  batch_id?: string;
  batch_number?: string;
  quantity: Quantity;
  reservation_status?: string;
};

export type Dispatch = {
  id: string;
  dispatch_number: string;
  order_id: string;
  order_number: string;
  organisation_id: string;
  organisation_name: string;
  facility_id: string;
  facility_name: string;
  dispatch_date?: string;
  status: DispatchStatus;
  invoice_reference?: string;
  eway_bill_number?: string;
  notes?: string;
  items: DispatchLine[];
  dispatched_at?: string;
  dispatched_by?: EmployeeRef;
  cancelled_at?: string;
  cancel_reason?: string;
  shipment_id?: string;
  shipment_number?: string;
  shipment_status?: TransportStatus;
  created_by?: EmployeeRef;
  created_at: string;
  updated_at: string;
  version: number;
};

export type FulfilmentLine = {
  order_item_id: string;
  line_no: number;
  product_id: string;
  variant_id: string;
  sku: string;
  description?: string;
  batch_tracked: boolean;
  ordered: Quantity;
  in_open_dispatches: Quantity;
  dispatched: Quantity;
  remaining: Quantity;
};

export type Fulfilment = {
  order_id: string;
  order_number: string;
  organisation_id: string;
  organisation_name: string;
  status: string;
  dispatchable: boolean;
  lines: FulfilmentLine[];
};

// ---- labels ---------------------------------------------------------------------

export const FACILITY_TYPES = [
  { value: "warehouse", label: "Warehouse" },
  { value: "manufacturing", label: "Manufacturing" },
  { value: "combined", label: "Manufacturing and warehouse" },
  { value: "transit", label: "Transit" },
] as const;

export const BATCH_STATUS_LABELS: Record<BatchStatus, string> = {
  pending: "Awaiting quality release",
  released: "Released",
  quarantined: "Quarantined",
  rejected: "Rejected",
};

export const MOVEMENT_LABELS: Record<MovementType, string> = {
  receipt: "Receipt",
  production_output: "Production output",
  production_consumption: "Production use",
  dispatch: "Dispatch",
  transfer_in: "Transfer in",
  transfer_out: "Transfer out",
  adjustment_in: "Adjustment (add)",
  adjustment_out: "Adjustment (remove)",
  return_in: "Customer return",
};

export const ADJUSTMENT_STATUS_LABELS: Record<AdjustmentStatus, string> = {
  pending: "Awaiting approval",
  approved: "Approved and posted",
  rejected: "Rejected",
  cancelled: "Withdrawn",
};

export const DISPATCH_STATUS_LABELS: Record<DispatchStatus, string> = {
  planned: "Planned",
  picking: "Picking",
  packed: "Packed",
  ready: "Ready to leave",
  dispatched: "Dispatched",
  cancelled: "Cancelled",
};

export const RESERVATION_LABELS: Record<string, string> = {
  active: "Reserved",
  consumed: "Issued",
  cancelled: "Released",
  released: "Released",
};

const STEPS: DispatchStatus[] = ["planned", "picking", "packed", "ready", "dispatched"];

/** Forward steps a dispatch may still take (steps may be skipped; never backwards). */
export function nextDispatchSteps(status: DispatchStatus): DispatchStep[] {
  const at = STEPS.indexOf(status);
  if (at < 0 || status === "dispatched") return [];
  return STEPS.slice(at + 1) as DispatchStep[];
}

export function inventoryTone(status: string): string {
  if (["released", "approved", "dispatched", "consumed"].includes(status)) return "badge-ok";
  if (["pending", "quarantined", "ready", "active"].includes(status)) return "badge-warn";
  if (["rejected", "cancelled"].includes(status)) return "badge-danger";
  return "";
}

/** "12.5 bottle". Display only. */
export function formatQty(q: Quantity | undefined | null): string {
  if (!q) return "—";
  const n = Number(q.value);
  const value = Number.isFinite(n) ? new Intl.NumberFormat("en-IN", { maximumFractionDigits: 4 }).format(n) : q.value;
  return `${value} ${q.unit}`;
}

export function isZero(q: Quantity | undefined | null): boolean {
  return !q || Number(q.value) === 0;
}

/** Why a batch cannot be reserved or dispatched, or null when it can. */
export function batchBlock(b: Pick<BatchStock, "status" | "expired" | "batch_number">): string | null {
  if (b.status && b.status !== "released") return `${BATCH_STATUS_LABELS[b.status]}`;
  if (b.expired) return "Expired";
  return null;
}

// ---- new dispatch draft ---------------------------------------------------------

export type DraftDispatchLine = { orderItemId: string; quantity: string; batchId: string };

/** Problems with a draft line before it is sent; the API re-checks everything. */
export function dispatchLineProblem(line: DraftDispatchLine, f: FulfilmentLine | undefined, available?: string): string | null {
  const qty = line.quantity.trim();
  if (!qty) return null; // blank lines are skipped
  if (!/^\d+(\.\d{1,4})?$/.test(qty) || Number(qty) <= 0) return "Enter a positive quantity (up to 4 decimals).";
  if (!f) return "This line is not on the order.";
  if (Number(qty) > Number(f.remaining.value)) return `Only ${formatQty(f.remaining)} left to dispatch.`;
  if (f.batch_tracked && !line.batchId) return "Choose a batch.";
  if (available !== undefined && Number(qty) > Number(available)) return `Only ${available} ${f.remaining.unit} available.`;
  return null;
}

export function dispatchBody(orderId: string, facilityId: string, lines: DraftDispatchLine[], extra: Record<string, string>) {
  const body: Record<string, unknown> = {
    order_id: orderId,
    facility_id: facilityId,
    items: lines
      .filter((l) => l.quantity.trim())
      .map((l) => ({ order_item_id: l.orderItemId, quantity: { value: l.quantity.trim() }, ...(l.batchId ? { batch_id: l.batchId } : {}) })),
  };
  for (const [key, value] of Object.entries(extra)) if (value.trim()) body[key] = value.trim();
  return body;
}
