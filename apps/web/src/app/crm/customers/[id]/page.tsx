"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { LeadTable, useAssignees } from "@/components/Crm";
import { CustomerSales } from "@/components/CustomerSales";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import {
  ORGANISATION_TYPES,
  humanise,
  type Address,
  type Contact,
  type Customer360,
  type Organisation,
} from "@/lib/crm";
import { formatDateTime } from "@/lib/format";
import { useSession } from "@/lib/session";

const STATUSES = ["prospect", "active", "on_hold", "inactive", "blocked"] as const;
const LANGUAGES: Record<string, string> = { en: "English", hi: "Hindi", gu: "Gujarati" };
const ADDRESS_TYPES = ["billing", "delivery", "registered", "other"] as const;

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Customer360 };

export default function CustomerPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("crm.organisations.read");
  const canManage = can("crm.organisations.manage");
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<Customer360>(`/organisations/${id}/360`);
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [id]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="customers" />;
  if (load.status === "loading") return <Loading />;
  if (load.status === "error") {
    return load.error.status === 404 ? (
      <div className="notice notice-warn" role="alert">
        <strong>Customer not found.</strong>
        <p>
          It may not exist, or it is outside your territory or assigned accounts. <Link href="/crm/customers">Back to customers</Link>
        </p>
      </div>
    ) : (
      <ErrorNotice error={load.error} onRetry={() => void refresh()} />
    );
  }

  const { organisation: org, contacts, addresses, leads, activities, not_yet_available } = load.data;
  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/crm/customers">Customers</Link>
          </p>
          <h1>{org.name}</h1>
          <p className="muted">
            {humanise(org.organisation_type)} ·{" "}
            <span className={`badge ${org.status === "active" ? "badge-ok" : org.status === "blocked" ? "badge-danger" : ""}`}>
              {humanise(org.status)}
            </span>
            {org.roles.length ? ` · Roles: ${org.roles.map(humanise).join(", ")}` : ""}
          </p>
        </div>
      </div>
      <div className="split">
        <div className="stack">
          <section className="card">
            <h2 className="section">Contacts</h2>
            <Contacts contacts={contacts} organisationId={org.id} canManage={canManage} onChange={refresh} />
          </section>
          <section className="card">
            <h2 className="section">Leads</h2>
            {leads.length ? <LeadTable leads={leads} showFollowUp={false} /> : <p className="muted">No leads linked.</p>}
          </section>
          <CustomerSales organisationId={org.id} blocked={org.status === "blocked" || org.status === "inactive"} />
          <section className="card">
            <h2 className="section">Activity</h2>
            {activities.length ? (
              <ol className="timeline">
                {activities.map((a) => (
                  <li key={a.id}>
                    <strong>{a.subject}</strong>
                    <span className="muted small">
                      {formatDateTime(a.occurred_at ?? a.created_at)}
                      {a.created_by_name ? ` · ${a.created_by_name}` : ""}
                    </span>
                    {a.outcome ? <div>{a.outcome}</div> : null}
                    {a.notes ? <div className="muted small" style={{ whiteSpace: "pre-wrap" }}>{a.notes}</div> : null}
                  </li>
                ))}
              </ol>
            ) : (
              <p className="muted">No activity yet.</p>
            )}
          </section>
          <section className="card">
            <h2 className="section">Not yet available</h2>
            <p className="muted small">These parts of the customer view arrive in later phases. Nothing here is estimated or invented.</p>
            <div className="tags">
              {not_yet_available.map((item) => (
                <span key={item} className="badge">
                  {humanise(item)}
                </span>
              ))}
            </div>
          </section>
        </div>
        <div className="stack">
          <section className="card">
            <h2 className="section">Details</h2>
            <dl className="kv">
              <dt>Phone</dt>
              <dd>{org.phone ?? "—"}</dd>
              <dt>Email</dt>
              <dd>{org.email ?? "—"}</dd>
              <dt>GSTIN</dt>
              <dd>{org.gstin ?? "—"}</dd>
              <dt>Owner</dt>
              <dd>{org.owner?.full_name ?? "—"}</dd>
              <dt>Created</dt>
              <dd>{formatDateTime(org.created_at)}</dd>
            </dl>
            {org.notes ? <p style={{ whiteSpace: "pre-wrap" }}>{org.notes}</p> : null}
            {canManage ? <EditOrganisation key={org.version} org={org} onSaved={refresh} /> : null}
          </section>
          <section className="card">
            <h2 className="section">Addresses</h2>
            <Addresses addresses={addresses} organisationId={org.id} canManage={canManage} onChange={refresh} />
          </section>
        </div>
      </div>
    </>
  );
}

function EditOrganisation({ org, onSaved }: { org: Organisation; onSaved: () => Promise<void> }) {
  const { can } = useSession();
  const canAssign = can("crm.leads.assign");
  const assignees = useAssignees(canAssign);
  const initial = {
    name: org.name,
    organisation_type: org.organisation_type,
    status: org.status,
    phone: org.phone ?? "",
    email: org.email ?? "",
    gstin: org.gstin ?? "",
    owner_id: org.owner?.id ?? "",
    notes: org.notes ?? "",
  };
  const [form, setForm] = useState(initial);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (field: keyof typeof initial) => (e: { target: { value: string } }) => setForm({ ...form, [field]: e.target.value });

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const body: Record<string, unknown> = {};
    for (const field of Object.keys(initial) as (keyof typeof initial)[]) {
      if (form[field] !== initial[field]) body[field] = form[field].trim() === "" ? null : form[field].trim();
    }
    if (!canAssign) delete body.owner_id;
    if (Object.keys(body).length === 0) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/organisations/${org.id}`, { method: "PATCH", body, ifMatch: `"${org.version}"` });
      await onSaved();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <details style={{ marginTop: 12 }}>
      <summary style={{ cursor: "pointer" }}>Edit details</summary>
      <form className="stack" style={{ marginTop: 8 }} onSubmit={submit}>
        <label>
          Name
          <input required maxLength={200} value={form.name} onChange={set("name")} />
        </label>
        <label>
          Type
          <select value={form.organisation_type} onChange={set("organisation_type")}>
            {ORGANISATION_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Status
          <select value={form.status} onChange={set("status")}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {humanise(s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Phone
          <input type="tel" value={form.phone} onChange={set("phone")} />
        </label>
        <label>
          Email
          <input type="email" value={form.email} onChange={set("email")} />
        </label>
        <label>
          GSTIN
          <input maxLength={15} value={form.gstin} onChange={set("gstin")} />
        </label>
        {canAssign ? (
          <label>
            Account owner
            <select value={form.owner_id} onChange={set("owner_id")}>
              <option value="">No owner</option>
              {assignees.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label>
          Notes
          <textarea rows={3} maxLength={4000} value={form.notes} onChange={set("notes")} />
        </label>
        {error ? (
          error.status === 412 ? (
            <p className="notice notice-warn" role="alert">
              Someone else changed this customer. Reload the page and try again.
            </p>
          ) : (
            <ErrorNotice error={error} />
          )
        ) : null}
        <div>
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save changes"}
          </button>
        </div>
      </form>
    </details>
  );
}

function Contacts({
  contacts,
  organisationId,
  canManage,
  onChange,
}: {
  contacts: Contact[];
  organisationId: string;
  canManage: boolean;
  onChange: () => Promise<void>;
}) {
  const [error, setError] = useState<ApiError | null>(null);
  const empty = { name: "", designation: "", phone: "", whatsapp: "", email: "", preferred_language: "", whatsapp_opt_in_source: "" };
  const [optIn, setOptIn] = useState(false);
  const [form, setForm] = useState(empty);
  const [busy, setBusy] = useState(false);
  const set = (field: keyof typeof empty) => (e: { target: { value: string } }) => setForm({ ...form, [field]: e.target.value });

  async function patch(contact: Contact, body: Record<string, unknown>) {
    setError(null);
    try {
      await api(`/contacts/${contact.id}`, { method: "PATCH", body, ifMatch: `"${contact.version}"` });
      await onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body: Record<string, unknown> = Object.fromEntries(Object.entries(form).filter(([k, v]) => v.trim() !== "" && (optIn || k !== "whatsapp_opt_in_source")));
    if (optIn) body.whatsapp_opt_in = true;
    try {
      await api(`/organisations/${organisationId}/contacts`, { method: "POST", body });
      setForm(empty);
      setOptIn(false);
      await onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const visible = contacts.filter((c) => c.is_active);
  const inactive = contacts.length - visible.length;
  return (
    <div className="stack-sm">
      {visible.length === 0 ? <p className="muted">No active contacts.</p> : null}
      {visible.map((c) => (
        <div key={c.id} className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
          <div>
            <strong>{c.name}</strong> {c.is_primary ? <span className="badge badge-ok small">Primary</span> : null}
            <div className="muted small">
              {[c.designation, c.phone, c.whatsapp && c.whatsapp !== c.phone ? `WhatsApp ${c.whatsapp}` : null, c.email,
                c.preferred_language ? LANGUAGES[c.preferred_language] : null]
                .filter(Boolean)
                .join(" · ")}
            </div>
            {c.whatsapp ? (
              <div className="muted small">
                {c.whatsapp_opt_in
                  ? `WhatsApp opt-in recorded${c.whatsapp_opt_in_at ? ` ${formatDateTime(c.whatsapp_opt_in_at)}` : ""}${c.whatsapp_opt_in_source ? ` · ${c.whatsapp_opt_in_source}` : ""}`
                  : "No WhatsApp opt-in: GBO will not message this number."}
              </div>
            ) : null}
          </div>
          {canManage ? (
            <div className="row" style={{ gap: 4 }}>
              {!c.is_primary ? (
                <button className="btn-link small" onClick={() => void patch(c, { is_primary: true })}>
                  Make primary
                </button>
              ) : null}
              {c.whatsapp && !c.whatsapp_opt_in ? (
                <button
                  className="btn-link small"
                  onClick={() => {
                    const source = window.prompt("How did this contact agree to WhatsApp messages? (for example: said yes on a call)");
                    if (source && source.trim()) void patch(c, { whatsapp_opt_in: true, whatsapp_opt_in_source: source.trim() });
                  }}
                >
                  Record WhatsApp opt-in
                </button>
              ) : null}
              {c.whatsapp_opt_in ? (
                <button className="btn-link small" onClick={() => void patch(c, { whatsapp_opt_in: false })}>
                  Withdraw opt-in
                </button>
              ) : null}
              <button className="btn-link small" onClick={() => void patch(c, { is_active: false })}>
                Deactivate
              </button>
            </div>
          ) : null}
        </div>
      ))}
      {inactive ? <p className="muted small">{inactive} inactive contact(s) hidden.</p> : null}
      {error ? <ErrorNotice error={error} /> : null}
      {canManage ? (
        <details>
          <summary style={{ cursor: "pointer" }} className="small">
            Add contact
          </summary>
          <form className="row" style={{ marginTop: 8 }} onSubmit={add}>
            <label style={{ flex: "2 1 180px" }}>
              Name
              <input required maxLength={200} value={form.name} onChange={set("name")} />
            </label>
            <label style={{ flex: "1 1 140px" }}>
              Designation
              <input maxLength={120} value={form.designation} onChange={set("designation")} />
            </label>
            <label style={{ flex: "1 1 140px" }}>
              Phone
              <input type="tel" value={form.phone} onChange={set("phone")} />
            </label>
            <label style={{ flex: "1 1 140px" }}>
              WhatsApp
              <input type="tel" value={form.whatsapp} onChange={set("whatsapp")} />
            </label>
            <label style={{ flex: "1 1 180px" }}>
              Email
              <input type="email" value={form.email} onChange={set("email")} />
            </label>
            <label style={{ flex: "1 1 120px" }}>
              Language
              <select value={form.preferred_language} onChange={set("preferred_language")}>
                <option value="">Not set</option>
                {Object.entries(LANGUAGES).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {form.whatsapp.trim() ? (
              <>
                <label className="choice" style={{ flex: "1 1 100%" }}>
                  <input type="checkbox" checked={optIn} onChange={(e) => setOptIn(e.target.checked)} /> This contact agreed to receive WhatsApp messages
                  from GBO
                </label>
                {optIn ? (
                  <label style={{ flex: "1 1 100%" }}>
                    How they agreed
                    <input maxLength={200} required value={form.whatsapp_opt_in_source} onChange={set("whatsapp_opt_in_source")} placeholder="For example: said yes on a call" />
                  </label>
                ) : null}
              </>
            ) : null}
            <button className="btn btn-secondary" type="submit" disabled={busy || !form.name.trim()}>
              {busy ? "Adding…" : "Add contact"}
            </button>
          </form>
        </details>
      ) : null}
    </div>
  );
}

function Addresses({
  addresses,
  organisationId,
  canManage,
  onChange,
}: {
  addresses: Address[];
  organisationId: string;
  canManage: boolean;
  onChange: () => Promise<void>;
}) {
  const empty = { address_type: "delivery", line1: "", line2: "", village_city: "", district: "", state_region: "", postal_code: "", gst_state_code: "" };
  const [form, setForm] = useState(empty);
  const [isDefault, setIsDefault] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (field: keyof typeof empty) => (e: { target: { value: string } }) => setForm({ ...form, [field]: e.target.value });

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body: Record<string, unknown> = Object.fromEntries(Object.entries(form).filter(([, v]) => v.trim() !== ""));
    body.is_default = isDefault;
    try {
      await api(`/organisations/${organisationId}/addresses`, { method: "POST", body });
      setForm(empty);
      setIsDefault(false);
      await onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const active = addresses.filter((a) => a.is_active);
  return (
    <div className="stack-sm">
      {active.length === 0 ? <p className="muted">No addresses.</p> : null}
      {active.map((a) => (
        <div key={a.id}>
          <strong>{humanise(a.address_type)}</strong>
          {a.is_default ? <span className="badge badge-ok small" style={{ marginLeft: 6 }}>Default</span> : null}
          <div className="small">
            {[a.line1, a.line2, a.village_city, a.district, a.state_region, a.postal_code].filter(Boolean).join(", ")}
          </div>
          {a.gst_state_code ? <div className="muted small">GST state code {a.gst_state_code}</div> : null}
        </div>
      ))}
      {error ? <ErrorNotice error={error} /> : null}
      {canManage ? (
        <details>
          <summary style={{ cursor: "pointer" }} className="small">
            Add address
          </summary>
          <form className="stack-sm" style={{ marginTop: 8 }} onSubmit={add}>
            <label>
              Type
              <select value={form.address_type} onChange={set("address_type")}>
                {ADDRESS_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {humanise(t)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Line 1
              <input required maxLength={200} value={form.line1} onChange={set("line1")} />
            </label>
            <label>
              Line 2
              <input maxLength={200} value={form.line2} onChange={set("line2")} />
            </label>
            <label>
              Village / city
              <input maxLength={120} value={form.village_city} onChange={set("village_city")} />
            </label>
            <label>
              District
              <input maxLength={120} value={form.district} onChange={set("district")} />
            </label>
            <label>
              State
              <input maxLength={120} value={form.state_region} onChange={set("state_region")} />
            </label>
            <label>
              PIN code
              <input maxLength={12} value={form.postal_code} onChange={set("postal_code")} />
            </label>
            <label>
              GST state code <span className="muted small">(2 digits)</span>
              <input maxLength={2} inputMode="numeric" value={form.gst_state_code} onChange={set("gst_state_code")} />
            </label>
            <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
              Default {humanise(form.address_type).toLowerCase()} address
            </label>
            <div>
              <button className="btn btn-secondary" type="submit" disabled={busy || !form.line1.trim()}>
                {busy ? "Adding…" : "Add address"}
              </button>
            </div>
          </form>
        </details>
      ) : null}
    </div>
  );
}
