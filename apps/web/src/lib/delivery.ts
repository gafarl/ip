// Types and helpers for shipments, delivery confirmation, POD and claims (phase 4b, ADR 0008).
// Quantities are decimal strings; the server is the authority on every rule checked here.

import { ApiError, api, authHeaders, newIdempotencyKey, parseError } from "@/lib/api";
import type { EmployeeRef } from "@/lib/crm";
import type { Money, Quantity } from "@/lib/sales";

export type TransportStatus =
  | "dispatched"
  | "in_transit"
  | "delayed"
  | "exception"
  | "out_for_delivery"
  | "delivered"
  | "returned"
  | "cancelled";
export type ConfirmationStatus = "not_requested" | "requested" | "confirmed" | "discrepancy" | "not_received";
export type PodStatus = "missing" | "pending" | "verified" | "rejected";
export type Attention =
  | "overdue"
  | "awaiting_confirmation"
  | "discrepancy"
  | "pod_missing"
  | "pod_to_verify"
  | "claim_open"
  | "ready_to_close";
export type EventType =
  | "booked"
  | "picked_up"
  | "in_transit"
  | "delayed"
  | "reached_hub"
  | "out_for_delivery"
  | "delivered"
  | "exception"
  | "returned";

export type ShipmentLine = {
  id: string;
  line_no: number;
  dispatch_item_id: string;
  sku: string;
  description?: string;
  batch_number?: string;
  dispatched: Quantity;
  customer_received?: Quantity;
  damaged?: Quantity;
  short?: Quantity;
};

export type TrackingEvent = {
  id: string;
  event_type: EventType;
  event_time: string;
  location_text?: string;
  notes?: string;
  source: string;
  recorded_by?: string;
  recorded_by_name?: string;
  recorded_at: string;
};

export type Shipment = {
  id: string;
  shipment_number: string;
  dispatch_id: string;
  dispatch_number: string;
  order_id: string;
  order_number: string;
  organisation_id: string;
  organisation_name: string;
  facility_name: string;
  transporter_name: string;
  transport_mode: string;
  vehicle_number?: string;
  driver_phone?: string;
  lr_number?: string;
  tracking_mode: string;
  tracking_reference?: string;
  dispatched_at?: string;
  expected_delivery_at?: string;
  delivered_at?: string;
  notes?: string;
  status: TransportStatus;
  confirmation_status: ConfirmationStatus;
  pod_status: PodStatus;
  open_claims: number;
  attention: Attention[];
  confirmation_link?: { status: "live" | "used" | "expired" | "revoked"; expires_at: string; created_at: string };
  items: ShipmentLine[];
  tracking_events: TrackingEvent[];
  closed_at?: string;
  closed_by?: EmployeeRef;
  close_note?: string;
  cancelled_at?: string;
  cancel_reason?: string;
  created_by?: EmployeeRef;
  created_at: string;
  updated_at: string;
  version: number;
};

export type StoredFile = {
  id: string;
  file_name: string;
  content_type?: string;
  size_bytes?: number;
  purpose: string;
  status: string;
  scan_status: string;
  uploaded_by?: EmployeeRef;
  uploaded_at: string;
};

export type PodType = "signed_pod" | "delivery_photo" | "lorry_receipt" | "eway_bill" | "other";

export type Pod = {
  id: string;
  shipment_id: string;
  file_id: string;
  document_type: PodType;
  captured_at?: string;
  notes?: string;
  verification_status: "pending" | "verified" | "rejected";
  file?: StoredFile;
  uploaded_by?: EmployeeRef;
  uploaded_at: string;
  verified_by?: EmployeeRef;
  verified_at?: string;
  rejection_reason?: string;
  version: number;
};

export type DeliveryConfirmation = {
  id?: string;
  receipt_status: ReceiptStatus;
  confirmer_name: string;
  confirmer_phone?: string;
  confirmed_at: string;
  received_at?: string;
  condition?: string;
  notes?: string;
  verification_method: "secure_token" | "otp" | "verified_whatsapp" | "staff_recorded";
  recorded_by?: EmployeeRef;
  items?: ShipmentLine[];
};

export type Notification = {
  id: string;
  channel: string;
  template_code: string;
  event_type: string;
  language: string;
  recipient?: string;
  recipient_name?: string;
  send_status: "queued" | "sent" | "delivered" | "read" | "failed";
  provider?: string;
  sent_at?: string;
  failure_reason?: string;
  created_by?: EmployeeRef;
  created_at: string;
};

export type Issue = {
  id: string;
  shipment_id: string;
  issue_type: string;
  severity: string;
  description: string;
  status: string;
  resolution_notes?: string;
  reported_by?: EmployeeRef;
  reported_at: string;
  resolved_at?: string;
  version: number;
};

export type ClaimStatus = "open" | "under_review" | "approved" | "rejected" | "settled" | "closed";
export type ClaimType =
  | "shortage"
  | "damage"
  | "non_delivery"
  | "wrong_product"
  | "quality"
  | "freight"
  | "rejection"
  | "other";
export type Resolution = "credit_note" | "replacement" | "refund" | "write_off" | "no_action";

export type Claim = {
  id: string;
  claim_number: string;
  shipment_id: string;
  shipment_number: string;
  order_number: string;
  organisation_id: string;
  organisation_name: string;
  claim_type: ClaimType;
  description: string;
  claimed_amount?: Money;
  evidence: StoredFile[];
  confirmation_id?: string;
  status: ClaimStatus;
  resolution_type?: Resolution;
  approved_amount?: Money;
  decision_note?: string;
  decided_by?: EmployeeRef;
  decided_at?: string;
  settlement_reference?: string;
  settled_by?: EmployeeRef;
  settled_at?: string;
  close_note?: string;
  closed_at?: string;
  raised_by?: EmployeeRef;
  created_at: string;
  updated_at: string;
  version: number;
};

export type ReceiptStatus = "received_complete" | "received_with_discrepancy" | "not_received";

export type PublicView = {
  shipment_reference: string;
  dispatch_date?: string;
  transporter_name?: string;
  lr_number?: string;
  items: { line_ref: number; description: string; dispatched_quantity: Quantity }[];
  expires_at: string;
};

// ---- labels -------------------------------------------------------------------------------
export const TRANSPORT_LABELS: Record<TransportStatus, string> = {
  dispatched: "Dispatched",
  in_transit: "In transit",
  delayed: "Delayed",
  exception: "Problem in transit",
  out_for_delivery: "Out for delivery",
  delivered: "Delivered",
  returned: "Returned",
  cancelled: "Cancelled",
};

export const CONFIRMATION_LABELS: Record<ConfirmationStatus, string> = {
  not_requested: "Not requested",
  requested: "Link sent",
  confirmed: "Confirmed",
  discrepancy: "Difference reported",
  not_received: "Not received",
};

export const POD_LABELS: Record<PodStatus, string> = {
  missing: "No POD",
  pending: "POD to check",
  verified: "POD verified",
  rejected: "POD rejected",
};

export const ATTENTION_LABELS: Record<Attention, string> = {
  overdue: "Overdue",
  awaiting_confirmation: "Awaiting customer",
  discrepancy: "Difference reported",
  pod_missing: "POD missing",
  pod_to_verify: "POD to check",
  claim_open: "Claim not closed",
  ready_to_close: "Ready to close",
};

export const EVENT_LABELS: Record<EventType, string> = {
  booked: "Booked",
  picked_up: "Picked up",
  in_transit: "In transit",
  delayed: "Delayed",
  reached_hub: "Reached hub",
  out_for_delivery: "Out for delivery",
  delivered: "Delivered",
  exception: "Problem",
  returned: "Returned",
};

export const POD_TYPE_LABELS: Record<PodType, string> = {
  signed_pod: "Signed POD",
  delivery_photo: "Delivery photo",
  lorry_receipt: "Lorry receipt",
  eway_bill: "E-way bill",
  other: "Other",
};

export const CLAIM_STATUS_LABELS: Record<ClaimStatus, string> = {
  open: "Open",
  under_review: "Under review",
  approved: "Approved",
  rejected: "Rejected",
  settled: "Settled",
  closed: "Closed",
};

export const CLAIM_TYPE_LABELS: Record<ClaimType, string> = {
  shortage: "Shortage",
  damage: "Damage",
  non_delivery: "Not delivered",
  wrong_product: "Wrong product",
  quality: "Quality",
  freight: "Freight",
  rejection: "Rejected by customer",
  other: "Other",
};

export const RESOLUTION_LABELS: Record<Resolution, string> = {
  credit_note: "Credit note (in Tally)",
  replacement: "Replacement",
  refund: "Refund",
  write_off: "Write-off",
  no_action: "No action",
};

export const RECEIPT_LABELS: Record<ReceiptStatus, string> = {
  received_complete: "Received everything in good condition",
  received_with_discrepancy: "Received, with a difference",
  not_received: "Not received",
};

export function deliveryTone(status: string): string {
  if (["delivered", "confirmed", "verified", "settled", "closed", "sent", "ready_to_close"].includes(status))
    return "badge-ok";
  if (["discrepancy", "not_received", "rejected", "exception", "failed", "cancelled", "overdue", "claim_open"].includes(status))
    return "badge-danger";
  if (["delayed", "pending", "requested", "missing", "open", "under_review", "approved", "queued", "awaiting_confirmation", "pod_missing", "pod_to_verify"].includes(status))
    return "badge-warn";
  return "";
}

export type ClaimAction = "review" | "decide" | "settle" | "close";

/** Steps the claim can take next (the server enforces who may take them). */
export function claimActions(status: ClaimStatus): ClaimAction[] {
  switch (status) {
    case "open":
      return ["review", "decide", "close"];
    case "under_review":
      return ["decide", "close"];
    case "approved":
      return ["settle"];
    case "rejected":
    case "settled":
      return ["close"];
    default:
      return [];
  }
}

// ---- confirmation form --------------------------------------------------------------------
export type ConfirmLine = { lineRef: number; dispatched: string; received: string; damaged: string; reason: string };

const DECIMAL = /^\d+(\.\d{1,4})?$/;

/** The same checks the server makes, so the customer sees them before submitting. */
export function confirmationProblem(status: ReceiptStatus, lines: ConfirmLine[], condition: string): string | null {
  for (const l of lines) {
    if (status === "not_received") continue;
    if (!DECIMAL.test(l.received.trim())) return `Line ${l.lineRef}: enter the quantity received.`;
    if (l.damaged.trim() && !DECIMAL.test(l.damaged.trim())) return `Line ${l.lineRef}: enter a number for damaged.`;
    const received = Number(l.received);
    if (received > Number(l.dispatched)) return `Line ${l.lineRef}: more than was sent (${l.dispatched}).`;
    if (Number(l.damaged || 0) > received) return `Line ${l.lineRef}: damaged cannot be more than received.`;
  }
  const exact = lines.every((l) => Number(l.received) === Number(l.dispatched) && Number(l.damaged || 0) === 0);
  const good = condition === "" || condition === "good";
  if (status === "received_complete" && !(exact && good))
    return "Some quantities or the condition differ. Choose 'Received, with a difference'.";
  if (status === "received_with_discrepancy" && exact && good)
    return "Say which quantity was short or damaged, or what was wrong.";
  return null;
}

export function confirmationBody(
  status: ReceiptStatus,
  lines: ConfirmLine[],
  extra: { confirmer_name: string; confirmer_phone?: string; condition?: string; notes?: string },
): Record<string, unknown> {
  const body: Record<string, unknown> = { confirmer_name: extra.confirmer_name.trim(), receipt_status: status };
  if (extra.confirmer_phone?.trim()) body.confirmer_phone = extra.confirmer_phone.trim();
  if (extra.condition) body.condition = extra.condition;
  if (extra.notes?.trim()) body.notes = extra.notes.trim();
  if (status === "received_with_discrepancy") {
    body.items = lines.map((l) => {
      const item: Record<string, unknown> = { line_ref: l.lineRef, received_quantity: { value: l.received.trim() } };
      if (l.damaged.trim() && Number(l.damaged) > 0) item.damaged_quantity = { value: l.damaged.trim() };
      if (l.reason.trim()) item.discrepancy_reason = l.reason.trim();
      return item;
    });
  }
  return body;
}

// ---- files --------------------------------------------------------------------------------
export const ACCEPTED_FILES = "application/pdf,image/jpeg,image/png,image/webp";
export const MAX_FILE_BYTES = 10 * 1024 * 1024;

/** Upload intent URLs are absolute; send the bytes through the same-origin proxy. */
export function sameOriginPath(url: string): string {
  const parsed = new URL(url, "http://localhost");
  return `${parsed.pathname}${parsed.search}`;
}

export async function uploadFile(
  file: File,
  purpose: "pod" | "claim_evidence",
  related: { type: "shipment" | "claim"; id: string },
): Promise<string> {
  if (file.size > MAX_FILE_BYTES) {
    throw new ApiError({ status: 422, code: "VALIDATION_ERROR", message: "Files can be at most 10 MB.", requestId: null });
  }
  const { data } = await api<{ file_id: string; upload_url: string }>("/files/upload-intents", {
    method: "POST",
    idempotencyKey: newIdempotencyKey(),
    body: {
      file_name: file.name,
      content_type: file.type || "application/octet-stream",
      size_bytes: file.size,
      purpose,
      related_entity_type: related.type,
      related_entity_id: related.id,
    },
  });
  const response = await fetch(sameOriginPath(data.upload_url), {
    method: "PUT",
    headers: { "Content-Type": file.type },
    body: file,
  });
  if (!response.ok) throw await parseError(response);
  return data.file_id;
}

export async function openFile(fileId: string, name: string): Promise<void> {
  const response = await fetch(`/api/v1/files/${fileId}/content`, { headers: authHeaders(), cache: "no-store" });
  if (!response.ok) throw await parseError(response);
  const url = URL.createObjectURL(await response.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.rel = "noopener";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
