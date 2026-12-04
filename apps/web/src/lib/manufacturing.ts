// Types and helpers for the phase-6a manufacturing screens (ADR 0010).
// Quantities are decimal strings in the variant's sales unit; the API does all arithmetic.

import type { EmployeeRef } from "@/lib/crm";
import { isDecimal, type Quantity } from "@/lib/sales";

export type BomStatus = "draft" | "approved" | "retired";
export type ProductionStatus = "planned" | "released" | "in_progress" | "completed" | "cancelled";

export type BomItem = { id: string; line_no: number; input_variant_id: string; sku: string; name: string; quantity: Quantity };
export type Bom = {
  id: string;
  bom_version: string;
  status: BomStatus;
  output_variant_id: string;
  output_sku: string;
  output_name: string;
  output_quantity: Quantity;
  items: BomItem[];
  notes?: string;
  created_by?: EmployeeRef;
  approved_by?: EmployeeRef;
  approved_at?: string;
  created_at: string;
  version: number;
};

export type MaterialRequirement = { bom_item_id: string; line_no: number; input_variant_id: string; sku: string; name: string; required: Quantity; issued: Quantity };
export type MaterialIssue = { id: string; bom_item_id: string; sku: string; batch_number?: string; quantity: Quantity; issued_by?: EmployeeRef; issued_at: string };

export type ProductionOrder = {
  id: string;
  production_order_number: string;
  status: ProductionStatus;
  facility_id: string;
  facility_name: string;
  bom_id: string;
  bom_version: string;
  variant_id: string;
  sku: string;
  name: string;
  planned_quantity: Quantity;
  actual_output?: Quantity;
  output_batch_id?: string;
  output_batch_number?: string;
  completed_at?: string;
  cancel_reason?: string;
  created_by?: EmployeeRef;
  completed_by?: EmployeeRef;
  created_at: string;
  materials: MaterialRequirement[];
  issues: MaterialIssue[];
  version: number;
};

export type QcTest = {
  id: string;
  parameter: string;
  unit?: string;
  spec_min?: string;
  spec_max?: string;
  result_value?: string;
  result_text?: string;
  outcome: "pass" | "fail";
  tested_by?: EmployeeRef;
  tested_at: string;
  note?: string;
  superseded: boolean;
};
export type QcSummary = {
  batch_id: string;
  batch_number: string;
  batch_status: string;
  from_production: boolean;
  tests: QcTest[];
  ready_for_release: boolean;
  blockers: string[];
};

export type Genealogy = {
  batch_id: string;
  batch_number: string;
  produced_by?: { id: string; production_order_number: string; status: string };
  inputs: { batch_number?: string; sku: string; name: string; quantity: Quantity }[];
  used_in: { id: string; production_order_number: string; output_batch_number?: string }[];
};

export const BOM_STATUS_LABELS: Record<BomStatus, string> = { draft: "Draft", approved: "Approved", retired: "Retired" };
export const PRODUCTION_STATUS_LABELS: Record<ProductionStatus, string> = {
  planned: "Planned",
  released: "Released",
  in_progress: "In progress",
  completed: "Completed",
  cancelled: "Cancelled",
};

export function manufacturingTone(status: string): string {
  if (status === "approved" || status === "completed" || status === "released" || status === "pass") return "badge-ok";
  if (status === "retired" || status === "cancelled" || status === "fail") return "badge-danger";
  return "badge-warn";
}

/** Outstanding quantity of a material line (never negative); 0 when not a number. */
export function stillToIssue(m: MaterialRequirement): number {
  const left = Number(m.required.value) - Number(m.issued.value);
  return Number.isFinite(left) && left > 0 ? Math.round(left * 10000) / 10000 : 0;
}

export function materialsComplete(order: Pick<ProductionOrder, "materials">): boolean {
  return order.materials.length > 0 && order.materials.every((m) => Number(m.issued.value) > 0);
}

export type IssueDraft = { bomItemId: string; batchId: string; quantity: string };

/** Why an issue line cannot be sent, or null. Blank quantity means "skip this line". */
export function issueLineProblem(line: IssueDraft, batchTracked: boolean): string | null {
  if (line.quantity.trim() === "") return null;
  if (!isDecimal(line.quantity) || Number(line.quantity) <= 0) return "Enter a quantity above zero.";
  if (batchTracked && !line.batchId) return "Choose a batch.";
  return null;
}

export function issueBody(lines: IssueDraft[]): { lines: { bom_item_id: string; batch_id?: string; quantity: { value: string } }[] } {
  return {
    lines: lines
      .filter((l) => l.quantity.trim() !== "")
      .map((l) => ({ bom_item_id: l.bomItemId, ...(l.batchId ? { batch_id: l.batchId } : {}), quantity: { value: l.quantity.trim() } })),
  };
}

/** Mirrors the API rule so people see the mistake before sending: a numeric result inside the limits must be a pass. */
export function qcOutcomeProblem(t: { result_value: string; spec_min: string; spec_max: string; outcome: "pass" | "fail" }): string | null {
  const value = t.result_value.trim();
  if (value === "") return null;
  const hasMin = t.spec_min.trim() !== "";
  const hasMax = t.spec_max.trim() !== "";
  if (!hasMin && !hasMax) return null;
  const n = Number(value);
  const inside = (!hasMin || n >= Number(t.spec_min)) && (!hasMax || n <= Number(t.spec_max));
  if (inside && t.outcome === "fail") return "The result is inside the limits, so the outcome should be pass.";
  if (!inside && t.outcome === "pass") return "The result is outside the limits, so the outcome should be fail.";
  return null;
}

export function formatLimits(t: Pick<QcTest, "spec_min" | "spec_max" | "unit">): string {
  const unit = t.unit ? ` ${t.unit}` : "";
  if (t.spec_min && t.spec_max) return `${t.spec_min}–${t.spec_max}${unit}`;
  if (t.spec_min) return `at least ${t.spec_min}${unit}`;
  if (t.spec_max) return `at most ${t.spec_max}${unit}`;
  return "no limits given";
}
