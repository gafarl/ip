// Types and helpers for the phase-6b agronomy screens (ADR 0011).
// The API decides who may review; these helpers only avoid showing buttons that cannot work.

import type { EmployeeRef } from "@/lib/crm";

export type CaseStatus = "open" | "assigned" | "investigating" | "recommendation_given" | "follow_up" | "resolved" | "closed";
export type ReviewStatus = "pending_review" | "approved" | "rejected";
export type Outcome = "effective" | "partly_effective" | "not_effective" | "unknown";
export type Severity = "low" | "medium" | "high" | "critical";

export type Farm = {
  id: string;
  organisation_id: string;
  organisation_name: string;
  farm_name?: string;
  primary_crop?: string;
  variety?: string;
  irrigation_source?: string;
  location_text?: string;
  area?: string;
  area_uom?: string;
  attributes: Record<string, unknown>;
  created_by?: EmployeeRef;
  created_at: string;
  version: number;
};

export type RecommendationItem = { product_id?: string; product_name?: string; dose?: string; application_method?: string; timing?: string };

export type Recommendation = {
  id: string;
  case_id: string;
  case_number: string;
  recommendation_text: string;
  items: RecommendationItem[];
  safety_notes?: string;
  source_references: string[];
  ai_generated: boolean;
  author?: EmployeeRef;
  created_at: string;
  review_status: ReviewStatus;
  reviewed_by?: EmployeeRef;
  reviewed_at?: string;
  review_note?: string;
  follow_up_date?: string;
  outcome?: Outcome;
  outcome_notes?: string;
  outcome_recorded_by?: EmployeeRef;
  version: number;
};

export type AgronomyCase = {
  id: string;
  case_number: string;
  status: CaseStatus;
  organisation_id: string;
  organisation_name: string;
  farm_id?: string;
  farm_name?: string;
  crop: string;
  variety?: string;
  growth_stage?: string;
  problem_summary: string;
  symptoms: string[];
  severity?: Severity;
  attributes: Record<string, unknown>;
  assigned_to?: EmployeeRef;
  created_by?: EmployeeRef;
  opened_at: string;
  resolved_at?: string;
  recommendation_count: number;
  pending_review_count: number;
  recommendations?: Recommendation[];
  version: number;
};

export const CASE_STATUS_LABELS: Record<CaseStatus, string> = {
  open: "Open",
  assigned: "Assigned",
  investigating: "Investigating",
  recommendation_given: "Recommendation approved",
  follow_up: "Follow-up",
  resolved: "Resolved",
  closed: "Closed",
};
export const REVIEW_LABELS: Record<ReviewStatus, string> = { pending_review: "Pending review", approved: "Approved", rejected: "Rejected" };
export const OUTCOME_LABELS: Record<Outcome, string> = { effective: "Effective", partly_effective: "Partly effective", not_effective: "Not effective", unknown: "Unknown" };

/** Manual status moves the API accepts (the system sets assigned and recommendation_given). */
export const NEXT_STATUSES: Record<CaseStatus, ("investigating" | "follow_up" | "resolved" | "closed")[]> = {
  open: ["investigating", "resolved", "closed"],
  assigned: ["investigating", "resolved", "closed"],
  investigating: ["follow_up", "resolved", "closed"],
  recommendation_given: ["investigating", "follow_up", "resolved", "closed"],
  follow_up: ["investigating", "resolved", "closed"],
  resolved: ["investigating", "closed"],
  closed: [],
};

export function agronomyTone(status: string): string {
  if (status === "approved" || status === "resolved" || status === "closed" || status === "effective") return "badge-ok";
  if (status === "rejected" || status === "not_effective" || status === "critical") return "badge-danger";
  return "badge-warn";
}

/** Whether to offer approve/reject: pending, and not written by the viewer. */
export function canReviewHere(rec: Pick<Recommendation, "review_status" | "author">, me: string | null, hasPermission: boolean): boolean {
  return hasPermission && rec.review_status === "pending_review" && me !== null && rec.author?.id !== me;
}

/** Why the viewer cannot review a pending recommendation, or null when they can or it is not pending. */
export function reviewBlocker(rec: Pick<Recommendation, "review_status" | "author">, me: string | null, hasPermission: boolean): string | null {
  if (rec.review_status !== "pending_review") return null;
  if (me !== null && rec.author?.id === me) return "You wrote this, so someone else must review it.";
  if (!hasPermission) return "Waiting for a reviewer.";
  return null;
}

export function itemSummary(item: RecommendationItem): string {
  const parts = [item.product_name, item.dose && `dose: ${item.dose}`, item.application_method && `method: ${item.application_method}`, item.timing && `timing: ${item.timing}`];
  return parts.filter(Boolean).join(" · ") || "—";
}

/** Splits free text (one entry per line) into trimmed, non-empty entries. */
export function splitLines(text: string): string[] {
  return text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
}

export type AttributeDraft = { key: string; value: string };

const KEY = /^[a-z][a-z0-9_]{0,59}$/;

/** Why crop-detail rows cannot be sent, or null. Blank rows are ignored. */
export function attributeProblem(rows: AttributeDraft[]): string | null {
  const filled = rows.filter((r) => r.key.trim() || r.value.trim());
  const seen = new Set<string>();
  for (const r of filled) {
    const key = r.key.trim();
    if (!KEY.test(key)) return `Name “${key}” must be lower-case letters, digits and underscores, starting with a letter.`;
    if (!r.value.trim()) return `Give a value for “${key}”.`;
    if (seen.has(key)) return `“${key}” is listed twice.`;
    seen.add(key);
  }
  return filled.length > 30 ? "At most 30 details." : null;
}

export function attributesBody(rows: AttributeDraft[]): Record<string, string> {
  return Object.fromEntries(rows.filter((r) => r.key.trim() && r.value.trim()).map((r) => [r.key.trim(), r.value.trim()]));
}
