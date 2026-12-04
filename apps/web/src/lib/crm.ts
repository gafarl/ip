// CRM types and labels (phase 2). Mirrors apps/api/gbo_api/modules/crm/schemas.py.
// The API omits null fields, so optional properties may be absent.

import type { PageMeta } from "@/lib/api";

export type EmployeeRef = { id: string; full_name: string; employee_code?: string };

export type LeadStatus = "new" | "assigned" | "contacted" | "qualified" | "converted" | "lost" | "junk";

export type Lead = {
  id: string;
  lead_number: string;
  name?: string;
  phone?: string;
  email?: string;
  organisation_name?: string;
  organisation_type?: string;
  gstin?: string;
  source?: string;
  source_name?: string;
  source_detail?: string;
  campaign?: string;
  crop_interest: string[];
  territory_id?: string;
  owner_id?: string;
  owner?: EmployeeRef;
  status: LeadStatus;
  priority: "low" | "normal" | "high" | "urgent";
  next_follow_up_at?: string;
  notes?: string;
  lost_reason?: string;
  duplicate_check: "new_record" | "possible_duplicate" | "reviewed";
  matched_organisation_id?: string;
  organisation_id?: string;
  contact_id?: string;
  converted_at?: string;
  created_at: string;
  updated_at: string;
  version: number;
};

export type DuplicateMatch = {
  id: string;
  organisation_id?: string;
  lead_id?: string;
  label: string;
  match_reason: string;
  status: "pending" | "confirmed" | "dismissed";
  resolved_by?: EmployeeRef;
  resolved_at?: string;
  resolution_note?: string;
};

export type LeadDetail = Lead & { possible_matches: DuplicateMatch[] };
export type LeadPage = { items: Lead[]; meta: PageMeta };

export type CaptureResult = {
  lead: Lead;
  duplicate_check: "new_record" | "possible_duplicate" | "matched_existing";
  possible_matches: { organisation_id?: string; lead_id?: string; match_reason: string; label: string }[];
};

export type Activity = {
  id: string;
  lead_id?: string;
  organisation_id?: string;
  activity_type: string;
  subject: string;
  notes?: string;
  outcome?: string;
  occurred_at?: string;
  next_follow_up_at?: string;
  status: string;
  created_by_name?: string;
  created_at: string;
};

export type Organisation = {
  id: string;
  name: string;
  organisation_type: string;
  roles: string[];
  phone?: string;
  email?: string;
  gstin?: string;
  country_code: string;
  territory_id?: string;
  notes?: string;
  status: string;
  owner?: EmployeeRef;
  created_at: string;
  updated_at: string;
  version: number;
};

export type Contact = {
  id: string;
  organisation_id: string;
  name: string;
  designation?: string;
  phone?: string;
  whatsapp?: string;
  email?: string;
  is_primary: boolean;
  is_active: boolean;
  preferred_language?: string;
  whatsapp_opt_in?: boolean;
  whatsapp_opt_in_at?: string;
  whatsapp_opt_in_source?: string;
  version: number;
};

export type Address = {
  id: string;
  address_type: string;
  label?: string;
  line1: string;
  line2?: string;
  village_city?: string;
  district?: string;
  state_region?: string;
  postal_code?: string;
  gst_state_code?: string;
  is_default: boolean;
  is_active: boolean;
};

export type Customer360 = {
  organisation: Organisation;
  contacts: Contact[];
  addresses: Address[];
  leads: Lead[];
  activities: Activity[];
  not_yet_available: string[];
};

export type LeadSource = { id: string; code: string; name: string; is_active: boolean };
export type Territory = { id: string; name: string; territory_type: string; parent_id?: string; is_active: boolean };

export const LEAD_STATUS_LABELS: Record<LeadStatus, string> = {
  new: "New",
  assigned: "Assigned",
  contacted: "Contacted",
  qualified: "Qualified",
  converted: "Converted",
  lost: "Lost",
  junk: "Junk",
};

// Mirrors TRANSITIONS in apps/api/gbo_api/modules/crm/leads.py; the API is authoritative.
export const LEAD_TRANSITIONS: Record<LeadStatus, LeadStatus[]> = {
  new: ["assigned", "contacted", "qualified", "lost", "junk"],
  assigned: ["contacted", "qualified", "lost", "junk"],
  contacted: ["qualified", "lost", "junk"],
  qualified: ["contacted", "lost", "junk"],
  lost: ["contacted"],
  junk: ["contacted"],
  converted: [],
};

export const ORGANISATION_TYPES: { value: string; label: string }[] = [
  { value: "farmer", label: "Farmer" },
  { value: "retailer", label: "Retailer" },
  { value: "dealer", label: "Dealer" },
  { value: "distributor", label: "Distributor" },
  { value: "super_stockist", label: "Super stockist" },
  { value: "oem", label: "OEM" },
  { value: "private_label", label: "Private label" },
  { value: "institutional_buyer", label: "Institutional buyer" },
  { value: "institution", label: "Institution" },
  { value: "export_buyer", label: "Export buyer" },
  { value: "exporter", label: "Exporter" },
  { value: "importer", label: "Importer" },
  { value: "supplier", label: "Supplier" },
  { value: "transporter", label: "Transporter" },
  { value: "other", label: "Other" },
];

export const ACTIVITY_TYPES = [
  { value: "call", label: "Call" },
  { value: "whatsapp", label: "WhatsApp" },
  { value: "email", label: "Email" },
  { value: "meeting", label: "Meeting" },
  { value: "visit", label: "Visit" },
  { value: "note", label: "Note" },
] as const;

export const MATCH_REASON_LABELS: Record<string, string> = {
  phone: "same phone",
  email: "same email",
  gstin: "same GSTIN",
  organisation_name: "same business name",
  contact_phone: "a contact has this phone",
  contact_email: "a contact has this email",
};

export function humanise(value: string | undefined | null): string {
  if (!value) return "";
  const text = value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function matchReasons(reason: string): string {
  return reason
    .split(",")
    .map((r) => MATCH_REASON_LABELS[r.trim()] ?? humanise(r.trim()))
    .join(", ");
}

/** Value for <input type="datetime-local"> in the viewer's timezone. */
export function toLocalInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** Convert a datetime-local value (viewer's timezone) to ISO UTC, or undefined when empty. */
export function fromLocalInput(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export function endOfToday(now: Date = new Date()): Date {
  const end = new Date(now);
  end.setHours(23, 59, 59, 999);
  return end;
}

export function isOverdue(iso: string | undefined, now: Date = new Date()): boolean {
  return Boolean(iso) && new Date(iso as string).getTime() < now.getTime();
}
