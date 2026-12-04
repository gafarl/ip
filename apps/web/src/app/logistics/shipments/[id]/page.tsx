"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { DBadge, FileLink, FilePicker, nowLocal, toIso } from "@/components/Delivery";
import { ReasonButton } from "@/components/Sales";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import {
  ATTENTION_LABELS,
  CLAIM_STATUS_LABELS,
  CLAIM_TYPE_LABELS,
  CONFIRMATION_LABELS,
  EVENT_LABELS,
  POD_LABELS,
  POD_TYPE_LABELS,
  RECEIPT_LABELS,
  TRANSPORT_LABELS,
  confirmationBody,
  confirmationProblem,
  uploadFile,
  type Claim,
  type ClaimType,
  type ConfirmLine,
  type DeliveryConfirmation,
  type EventType,
  type Issue,
  type Notification,
  type Pod,
  type PodType,
  type ReceiptStatus,
  type Shipment,
} from "@/lib/delivery";
import { formatDateTime } from "@/lib/format";
import { formatQty } from "@/lib/inventory";
import { formatMoney, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; shipment: Shipment };

/** Runs one action and reports its error; every action reloads the whole page afterwards. */
function useAction(refresh: () => Promise<void>) {
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const run = useCallback(
    async (fn: () => Promise<unknown>): Promise<boolean> => {
      setBusy(true);
      setError(null);
      try {
        await fn();
        await refresh();
        return true;
      } catch (err) {
        if (!(err instanceof ApiError)) throw err;
        setError(err);
        if (err.status === 412) await refresh();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [refresh],
  );
  return { error, busy, run, clear: () => setError(null) };
}

export default function ShipmentPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("logistics.shipments.read");
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [tick, setTick] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<Shipment>(`/shipments/${id}`);
      setLoad({ status: "ok", shipment: data });
      setTick((t) => t + 1);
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

  if (!canRead) return <NoAccess what="shipments" />;
  if (load.status === "loading") return <Loading />;
  if (load.status === "error") {
    return load.error.status === 404 ? (
      <div className="notice notice-warn" role="alert">
        <strong>Shipment not found.</strong>
        <p>
          It may not exist, or it is outside your facilities. <Link href="/logistics/shipments">Back to shipments</Link>
        </p>
      </div>
    ) : (
      <ErrorNotice error={load.error} onRetry={() => void refresh()} />
    );
  }
  return <ShipmentView shipment={load.shipment} tick={tick} refresh={refresh} />;
}

function ShipmentView({ shipment: s, tick, refresh }: { shipment: Shipment; tick: number; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const active = !s.closed_at && !s.cancelled_at;
  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/logistics/shipments">Shipments</Link>
          </p>
          <h1>{s.shipment_number}</h1>
          <p className="muted">
            {can("logistics.dispatches.read") ? <Link href={`/logistics/dispatches/${s.dispatch_id}`}>{s.dispatch_number}</Link> : s.dispatch_number} ·{" "}
            {can("sales.orders.read") ? <Link href={`/sales/orders/${s.order_id}`}>{s.order_number}</Link> : s.order_number} · {s.organisation_name}
          </p>
          <div className="chips">
            <DBadge status={s.status} label={TRANSPORT_LABELS[s.status]} />
            <DBadge status={s.confirmation_status} label={CONFIRMATION_LABELS[s.confirmation_status]} />
            <DBadge status={s.pod_status} label={POD_LABELS[s.pod_status]} />
            {s.open_claims ? <DBadge status="claim_open" label={`${s.open_claims} claim${s.open_claims > 1 ? "s" : ""} not closed`} /> : null}
            {s.closed_at ? <span className="badge badge-ok">Closed</span> : null}
          </div>
        </div>
      </div>
      {s.attention.length > 0 && active ? (
        <div className="notice notice-warn" style={{ marginBottom: 16 }}>
          <strong>Needs: </strong>
          {s.attention.map((a) => ATTENTION_LABELS[a]).join(" · ")}
        </div>
      ) : null}
      <div className="split">
        <div className="stack">
          <Lines shipment={s} />
          <Tracking shipment={s} active={active} refresh={refresh} />
          <Confirmations shipment={s} active={active} tick={tick} refresh={refresh} />
          <Pods shipment={s} active={active} tick={tick} refresh={refresh} />
          <Claims shipment={s} tick={tick} refresh={refresh} />
          <Issues shipment={s} active={active} tick={tick} refresh={refresh} />
        </div>
        <div className="stack">
          <CustomerLink shipment={s} active={active} refresh={refresh} />
          <Details shipment={s} active={active} refresh={refresh} />
          <CloseCard shipment={s} active={active} refresh={refresh} />
          <Notifications shipment={s} tick={tick} />
        </div>
      </div>
    </>
  );
}

function Lines({ shipment: s }: { shipment: Shipment }) {
  const reported = s.items.some((i) => i.customer_received);
  return (
    <section className="card">
      <h2 className="section">Lines</h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Item</th>
              <th style={{ textAlign: "right" }}>Sent</th>
              {reported ? (
                <>
                  <th style={{ textAlign: "right" }}>Received</th>
                  <th style={{ textAlign: "right" }}>Damaged</th>
                  <th style={{ textAlign: "right" }}>Short</th>
                </>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {s.items.map((i) => (
              <tr key={i.id}>
                <td>{i.line_no}</td>
                <td>
                  <strong>{i.sku}</strong>
                  <div className="muted small">
                    {i.description}
                    {i.batch_number ? ` · batch ${i.batch_number}` : ""}
                  </div>
                </td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(i.dispatched)}</td>
                {reported ? (
                  <>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{i.customer_received ? formatQty(i.customer_received) : "—"}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{i.damaged ? formatQty(i.damaged) : "—"}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{i.short ? formatQty(i.short) : "—"}</td>
                  </>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const EVENT_CHOICES: EventType[] = ["picked_up", "in_transit", "reached_hub", "delayed", "out_for_delivery", "delivered", "exception", "returned"];

function Tracking({ shipment: s, active, refresh }: { shipment: Shipment; active: boolean; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const { error, busy, run } = useAction(refresh);
  const [form, setForm] = useState({ event_type: "in_transit" as EventType, event_time: nowLocal(), location_text: "", notes: "" });
  const events = [...s.tracking_events].sort((a, b) => b.event_time.localeCompare(a.event_time));
  return (
    <section className="card stack-sm">
      <h2 className="section">Tracking</h2>
      {events.length === 0 ? <p className="muted">No updates yet.</p> : null}
      <ol className="timeline">
        {events.map((e) => (
          <li key={e.id}>
            <strong>{EVENT_LABELS[e.event_type] ?? e.event_type}</strong>
            <span className="muted small">
              {" "}
              · {formatDateTime(e.event_time)}
              {e.location_text ? ` · ${e.location_text}` : ""}
            </span>
            {e.notes ? <div className="small">{e.notes}</div> : null}
            <div className="muted small">
              Recorded by {e.recorded_by_name ?? "—"} at {formatDateTime(e.recorded_at)}
            </div>
          </li>
        ))}
      </ol>
      {active && can("logistics.shipments.manage") ? (
        <form
          className="stack-sm no-print"
          onSubmit={async (e) => {
            e.preventDefault();
            const body: Record<string, string> = { event_type: form.event_type, event_time: toIso(form.event_time) ?? new Date().toISOString() };
            if (form.location_text.trim()) body.location_text = form.location_text.trim();
            if (form.notes.trim()) body.notes = form.notes.trim();
            const ok = await run(() => api(`/shipments/${s.id}/tracking-events`, { method: "POST", body, idempotencyKey: newIdempotencyKey() }));
            if (ok) setForm({ ...form, location_text: "", notes: "", event_time: nowLocal() });
          }}
        >
          <h3 className="small">Add an update</h3>
          <div className="grid">
            <label>
              What happened
              <select value={form.event_type} onChange={(e) => setForm({ ...form, event_type: e.target.value as EventType })}>
                {EVENT_CHOICES.map((t) => (
                  <option key={t} value={t}>
                    {EVENT_LABELS[t]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              When
              <input type="datetime-local" value={form.event_time} required onChange={(e) => setForm({ ...form, event_time: e.target.value })} />
            </label>
            <label>
              Where <span className="muted">(optional)</span>
              <input value={form.location_text} maxLength={200} onChange={(e) => setForm({ ...form, location_text: e.target.value })} />
            </label>
          </div>
          <label>
            Notes <span className="muted">(optional)</span>
            <input value={form.notes} maxLength={1000} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </label>
          <div>
            <button className="btn btn-secondary" type="submit" disabled={busy}>
              {busy ? "Saving…" : "Add update"}
            </button>
          </div>
          {form.event_type === "delivered" ? (
            <p className="muted small">Delivered by the transporter is not the customer&apos;s confirmation. Ask the customer to confirm separately.</p>
          ) : null}
          {error ? <ErrorNotice error={error} /> : null}
        </form>
      ) : null}
    </section>
  );
}

function CustomerLink({ shipment: s, active, refresh }: { shipment: Shipment; active: boolean; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const { error, busy, run } = useAction(refresh);
  const [preview, setPreview] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  if (!can("logistics.customer.notify")) return null;
  const link = s.confirmation_link;
  const done = ["confirmed", "discrepancy", "not_received"].includes(s.confirmation_status);
  return (
    <section className="card stack-sm no-print">
      <h2 className="section">Customer on WhatsApp</h2>
      <p className="muted small">
        Messages go to the customer&apos;s primary contact with a WhatsApp number and recorded opt-in. In this environment the WhatsApp provider only
        logs messages; nothing reaches a real phone.
      </p>
      {link ? (
        <p className="small">
          Confirmation link: <DBadge status={link.status === "live" ? "requested" : link.status === "used" ? "confirmed" : "cancelled"} label={link.status} /> · sent{" "}
          {formatDateTime(link.created_at)} · expires {formatDateTime(link.expires_at)}
        </p>
      ) : null}
      {active ? (
        <div className="row">
          <button
            className="btn btn-secondary"
            type="button"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                await api(`/shipments/${s.id}/notify-customer`, { method: "POST", body: { channels: ["whatsapp"] }, idempotencyKey: newIdempotencyKey() });
                setNotice("Dispatch update queued.");
              })
            }
          >
            Send dispatch update
          </button>
          {!done ? (
            <button
              className="btn btn-primary"
              type="button"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  const { data } = await api<{ preview_url?: string; expires_at: string }>(`/shipments/${s.id}/delivery-confirmation`, {
                    method: "POST",
                    body: { channels: ["whatsapp"] },
                    idempotencyKey: newIdempotencyKey(),
                  });
                  setPreview(data.preview_url ?? null);
                  setNotice(link?.status === "live" ? "New link queued; the previous link no longer works." : "Confirmation link queued.");
                })
              }
            >
              {link?.status === "live" ? "Send a new link" : "Ask customer to confirm"}
            </button>
          ) : null}
          {link?.status === "live" ? (
            <ReasonButton
              label="Revoke link"
              danger
              prompt="Why is the link revoked? The customer can no longer use it."
              onConfirm={async (reason) => {
                await run(() => api(`/shipments/${s.id}/delivery-confirmation/revoke`, { method: "POST", body: { reason }, ifMatch: `"${s.version}"` }));
                setPreview(null);
              }}
            />
          ) : null}
        </div>
      ) : null}
      {notice ? <p className="small">{notice}</p> : null}
      {preview ? (
        <div className="notice notice-warn small">
          <strong>Development only:</strong> the customer&apos;s link is{" "}
          <a href={preview} target="_blank" rel="noreferrer noopener">
            open confirmation page
          </a>
          . Production never shows it here.
        </div>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function Confirmations({ shipment: s, active, tick, refresh }: { shipment: Shipment; active: boolean; tick: number; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const [items, setItems] = useState<DeliveryConfirmation[]>([]);
  const [recording, setRecording] = useState(false);
  useEffect(() => {
    api<{ items: DeliveryConfirmation[] }>(`/shipments/${s.id}/delivery-confirmations`)
      .then(({ data }) => setItems(data.items))
      .catch(() => setItems([]));
  }, [s.id, tick]);
  const done = ["confirmed", "discrepancy", "not_received"].includes(s.confirmation_status);
  return (
    <section className="card stack-sm">
      <h2 className="section">Customer confirmation</h2>
      {items.length === 0 ? <p className="muted">The customer has not confirmed yet.</p> : null}
      {items.map((c, i) => (
        <div key={c.id ?? i} className="stack-sm">
          <p>
            <DBadge status={c.receipt_status === "received_complete" ? "confirmed" : "discrepancy"} label={RECEIPT_LABELS[c.receipt_status]} />{" "}
            <span className="small">
              by <strong>{c.confirmer_name}</strong> on {formatDateTime(c.confirmed_at)} ·{" "}
              {c.verification_method === "staff_recorded" ? `recorded by ${c.recorded_by?.full_name ?? "staff"}` : "via WhatsApp link"}
            </span>
          </p>
          {c.condition ? <p className="small">Condition: {c.condition}</p> : null}
          {c.notes ? <p className="small" style={{ whiteSpace: "pre-wrap" }}>{c.notes}</p> : null}
        </div>
      ))}
      {active && !done && can("logistics.shipments.manage") ? (
        recording ? (
          <StaffConfirmation shipment={s} onDone={async () => { setRecording(false); await refresh(); }} onCancel={() => setRecording(false)} />
        ) : (
          <div>
            <button className="btn btn-secondary no-print" type="button" onClick={() => setRecording(true)}>
              Record confirmation from a call
            </button>
          </div>
        )
      ) : null}
    </section>
  );
}

function StaffConfirmation({ shipment: s, onDone, onCancel }: { shipment: Shipment; onDone: () => Promise<void>; onCancel: () => void }) {
  const [receipt, setReceipt] = useState<ReceiptStatus>("received_complete");
  const [lines, setLines] = useState<ConfirmLine[]>(
    s.items.map((i) => ({ lineRef: i.line_no, dispatched: i.dispatched.value, received: i.dispatched.value, damaged: "", reason: "" })),
  );
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [condition, setCondition] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [key] = useState(newIdempotencyKey);
  const problem = confirmationProblem(receipt, lines, condition);
  const update = (i: number, patch: Partial<ConfirmLine>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (problem) return;
        setBusy(true);
        setError(null);
        try {
          const body = confirmationBody(receipt, lines, { confirmer_name: name, confirmer_phone: phone, condition, notes });
          await api(`/shipments/${s.id}/delivery-confirmations`, { method: "POST", body, idempotencyKey: key });
          await onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <p className="muted small">Use this when the customer confirms by phone or in person. It is recorded under your name.</p>
      <label>
        What the customer said
        <select value={receipt} onChange={(e) => setReceipt(e.target.value as ReceiptStatus)}>
          {(Object.keys(RECEIPT_LABELS) as ReceiptStatus[]).map((r) => (
            <option key={r} value={r}>
              {RECEIPT_LABELS[r]}
            </option>
          ))}
        </select>
      </label>
      {receipt === "received_with_discrepancy" ? (
        <>
          <label>
            Condition
            <select value={condition} onChange={(e) => setCondition(e.target.value)}>
              <option value="">Not stated</option>
              <option value="good">Good</option>
              <option value="damaged">Damaged</option>
              <option value="wet">Wet</option>
              <option value="tampered">Tampered</option>
              <option value="unknown">Unknown</option>
            </select>
          </label>
          {s.items.map((item, i) => (
            <div key={item.id} className="grid">
              <label>
                #{item.line_no} {item.sku} received ({item.dispatched.unit})
                <input inputMode="decimal" value={lines[i]?.received ?? ""} onChange={(e) => update(i, { received: e.target.value })} />
              </label>
              <label>
                Damaged
                <input inputMode="decimal" value={lines[i]?.damaged ?? ""} placeholder="0" onChange={(e) => update(i, { damaged: e.target.value })} />
              </label>
              <label>
                Reason
                <input value={lines[i]?.reason ?? ""} maxLength={500} onChange={(e) => update(i, { reason: e.target.value })} />
              </label>
            </div>
          ))}
        </>
      ) : null}
      <div className="grid">
        <label>
          Customer&apos;s name
          <input value={name} maxLength={120} required onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Phone <span className="muted">(optional)</span>
          <input value={phone} maxLength={20} inputMode="tel" onChange={(e) => setPhone(e.target.value)} />
        </label>
      </div>
      <label>
        Notes <span className="muted">(optional)</span>
        <textarea rows={2} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </label>
      {problem ? <p className="small" style={{ color: "var(--error-text)" }}>{problem}</p> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !!problem || !name.trim()}>
          {busy ? "Saving…" : "Record confirmation"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </form>
  );
}

function Pods({ shipment: s, active, tick, refresh }: { shipment: Shipment; active: boolean; tick: number; refresh: () => Promise<void> }) {
  const { can, state } = useSession();
  const { error, busy, run } = useAction(refresh);
  const [pods, setPods] = useState<Pod[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [docType, setDocType] = useState<PodType>("signed_pod");
  const [notes, setNotes] = useState("");
  const [pickerKey, setPickerKey] = useState(0);
  useEffect(() => {
    api<{ items: Pod[] }>(`/shipments/${s.id}/pod`)
      .then(({ data }) => setPods(data.items))
      .catch(() => setPods([]));
  }, [s.id, tick]);
  const me = state.status === "signed-in" ? state.me.employee_id : undefined;
  return (
    <section className="card stack-sm">
      <h2 className="section">Proof of delivery</h2>
      {pods.length === 0 ? <p className="muted">No documents yet.</p> : null}
      {pods.map((p) => (
        <div key={p.id} className="stack-sm" style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
          <p>
            <strong>{POD_TYPE_LABELS[p.document_type]}</strong> · {p.file ? <FileLink file={p.file} /> : "file"}{" "}
            <DBadge status={p.verification_status} label={p.verification_status === "pending" ? "To check" : p.verification_status === "verified" ? "Verified" : "Rejected"} />
          </p>
          <p className="muted small">
            Uploaded by {p.uploaded_by?.full_name ?? "—"} on {formatDateTime(p.uploaded_at)}
            {p.verified_at ? ` · ${p.verification_status} by ${p.verified_by?.full_name ?? "—"} on ${formatDateTime(p.verified_at)}` : ""}
          </p>
          {p.notes ? <p className="small">{p.notes}</p> : null}
          {p.rejection_reason ? <p className="small">Rejected: {p.rejection_reason}</p> : null}
          {p.verification_status === "pending" && can("logistics.pod.verify") ? (
            p.uploaded_by?.id === me ? (
              <p className="muted small">Someone other than the uploader checks this document.</p>
            ) : (
              <div className="row no-print">
                <button className="btn btn-primary" type="button" disabled={busy} onClick={() => void run(() => api(`/pod/${p.id}/verify`, { method: "POST", ifMatch: `"${p.version}"` }))}>
                  Verify
                </button>
                <ReasonButton
                  label="Reject"
                  danger
                  prompt="What is wrong with this document?"
                  onConfirm={async (reason) => {
                    await run(() => api(`/pod/${p.id}/reject`, { method: "POST", body: { reason }, ifMatch: `"${p.version}"` }));
                  }}
                />
              </div>
            )
          ) : null}
        </div>
      ))}
      {active && can("logistics.pod.manage") ? (
        <form
          className="stack-sm no-print"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!file) return;
            const ok = await run(async () => {
              const fileId = await uploadFile(file, "pod", { type: "shipment", id: s.id });
              const body: Record<string, string> = { file_id: fileId, document_type: docType };
              if (notes.trim()) body.notes = notes.trim();
              await api(`/shipments/${s.id}/pod`, { method: "POST", body, idempotencyKey: newIdempotencyKey() });
            });
            if (ok) {
              setFile(null);
              setNotes("");
              setPickerKey((k) => k + 1);
            }
          }}
        >
          <h3 className="small">Upload a document</h3>
          <div className="grid">
            <label>
              Type
              <select value={docType} onChange={(e) => setDocType(e.target.value as PodType)}>
                {(Object.keys(POD_TYPE_LABELS) as PodType[]).map((t) => (
                  <option key={t} value={t}>
                    {POD_TYPE_LABELS[t]}
                  </option>
                ))}
              </select>
            </label>
            <FilePicker key={pickerKey} label="File" onChange={(f, problem) => { setFile(f); setFileProblem(problem); }} />
          </div>
          <label>
            Notes <span className="muted">(optional)</span>
            <input value={notes} maxLength={1000} onChange={(e) => setNotes(e.target.value)} />
          </label>
          {fileProblem ? <p className="small" style={{ color: "var(--error-text)" }}>{fileProblem}</p> : null}
          <div>
            <button className="btn btn-secondary" type="submit" disabled={busy || !file}>
              {busy ? "Uploading…" : "Upload"}
            </button>
          </div>
        </form>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function Claims({ shipment: s, tick, refresh }: { shipment: Shipment; tick: number; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const [claims, setClaims] = useState<Claim[]>([]);
  const [raising, setRaising] = useState(false);
  useEffect(() => {
    api<Paged<Claim>>("/claims", { query: { shipment_id: s.id, page_size: 50 } })
      .then(({ data }) => setClaims(data.items))
      .catch(() => setClaims([]));
  }, [s.id, tick]);
  return (
    <section className="card stack-sm">
      <h2 className="section">Claims</h2>
      {claims.length === 0 ? <p className="muted">No claims.</p> : null}
      {claims.length > 0 ? (
        <ul className="stack-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {claims.map((c) => (
            <li key={c.id}>
              <Link href={`/logistics/claims/${c.id}`}>
                <strong>{c.claim_number}</strong>
              </Link>{" "}
              · {CLAIM_TYPE_LABELS[c.claim_type]} · <DBadge status={c.status} label={CLAIM_STATUS_LABELS[c.status]} />
              {c.claimed_amount ? <span className="small"> · claimed {formatMoney(c.claimed_amount)}</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
      {!s.cancelled_at && can("logistics.claims.raise") ? (
        raising ? (
          <RaiseClaim shipment={s} onDone={async () => { setRaising(false); await refresh(); }} onCancel={() => setRaising(false)} />
        ) : (
          <div>
            <button className="btn btn-secondary no-print" type="button" onClick={() => setRaising(true)}>
              Raise a claim
            </button>
          </div>
        )
      ) : null}
    </section>
  );
}

function RaiseClaim({ shipment: s, onDone, onCancel }: { shipment: Shipment; onDone: () => Promise<void>; onCancel: () => void }) {
  const [type, setType] = useState<ClaimType>(s.confirmation_status === "not_received" ? "non_delivery" : "shortage");
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fileProblem, setFileProblem] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [key] = useState(newIdempotencyKey);
  const amountOk = !amount.trim() || /^\d+(\.\d{1,2})?$/.test(amount.trim());
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          const body: Record<string, unknown> = { claim_type: type, description: description.trim() };
          if (amount.trim()) body.claimed_amount = { amount: amount.trim(), currency: "INR" };
          const { data } = await api<Claim>(`/shipments/${s.id}/claims`, { method: "POST", body, idempotencyKey: key });
          if (file) {
            const fileId = await uploadFile(file, "claim_evidence", { type: "claim", id: data.id });
            await api(`/claims/${data.id}/evidence`, { method: "POST", body: { file_ids: [fileId] } });
          }
          await onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="grid">
        <label>
          Type
          <select value={type} onChange={(e) => setType(e.target.value as ClaimType)}>
            {(Object.keys(CLAIM_TYPE_LABELS) as ClaimType[]).map((t) => (
              <option key={t} value={t}>
                {CLAIM_TYPE_LABELS[t]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Amount claimed (₹) <span className="muted">(optional)</span>
          <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
        </label>
      </div>
      <label>
        What happened
        <textarea rows={3} maxLength={4000} required value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <FilePicker label="Evidence (optional)" onChange={(f, problem) => { setFile(f); setFileProblem(problem); }} />
      {fileProblem ? <p className="small" style={{ color: "var(--error-text)" }}>{fileProblem}</p> : null}
      {!amountOk ? <p className="small" style={{ color: "var(--error-text)" }}>Enter the amount in rupees, e.g. 1250.50.</p> : null}
      <p className="muted small">A claim records the decision only. Credit notes are raised in Tally.</p>
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !description.trim() || !amountOk}>
          {busy ? "Saving…" : "Raise claim"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </form>
  );
}

const ISSUE_TYPES: [string, string][] = [
  ["delay", "Delay"],
  ["shortage", "Shortage"],
  ["damage", "Damage"],
  ["wrong_goods", "Wrong goods"],
  ["address_problem", "Address problem"],
  ["transporter_problem", "Transporter problem"],
  ["freight_dispute", "Freight dispute"],
  ["other", "Other"],
];
const ISSUE_STATUS: [string, string][] = [
  ["open", "Open"],
  ["investigating", "Investigating"],
  ["awaiting_customer", "Waiting for customer"],
  ["waiting_external", "Waiting for transporter"],
  ["resolved", "Resolved"],
  ["closed", "Closed"],
];

function Issues({ shipment: s, active, tick, refresh }: { shipment: Shipment; active: boolean; tick: number; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const canManage = can("logistics.shipments.manage");
  const { error, busy, run } = useAction(refresh);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ issue_type: "delay", severity: "medium", description: "" });
  useEffect(() => {
    api<{ items: Issue[] }>(`/shipments/${s.id}/issues`)
      .then(({ data }) => setIssues(data.items))
      .catch(() => setIssues([]));
  }, [s.id, tick]);
  if (issues.length === 0 && !(active && canManage)) return null;
  return (
    <section className="card stack-sm">
      <h2 className="section">Logistics issues</h2>
      {issues.length === 0 ? <p className="muted">No issues logged.</p> : null}
      {issues.map((i) => (
        <div key={i.id} className="stack-sm" style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
          <p>
            <strong>{ISSUE_TYPES.find(([v]) => v === i.issue_type)?.[1] ?? i.issue_type}</strong> · {i.severity} ·{" "}
            <DBadge status={["resolved", "closed"].includes(i.status) ? "closed" : "open"} label={ISSUE_STATUS.find(([v]) => v === i.status)?.[1] ?? i.status} />
          </p>
          <p className="small" style={{ whiteSpace: "pre-wrap" }}>{i.description}</p>
          <p className="muted small">
            {i.reported_by?.full_name ?? "—"} · {formatDateTime(i.reported_at)}
          </p>
          {canManage && !["closed"].includes(i.status) ? (
            <label className="no-print" style={{ maxWidth: 260 }}>
              Status
              <select
                value={i.status}
                disabled={busy}
                onChange={(e) => void run(() => api(`/logistics-issues/${i.id}`, { method: "PATCH", body: { status: e.target.value }, ifMatch: `"${i.version}"` }))}
              >
                {ISSUE_STATUS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
      ))}
      {active && canManage ? (
        adding ? (
          <form
            className="stack-sm no-print"
            onSubmit={async (e) => {
              e.preventDefault();
              const ok = await run(() =>
                api(`/shipments/${s.id}/issues`, { method: "POST", body: { ...form, description: form.description.trim() }, idempotencyKey: newIdempotencyKey() }),
              );
              if (ok) {
                setAdding(false);
                setForm({ ...form, description: "" });
              }
            }}
          >
            <div className="grid">
              <label>
                Type
                <select value={form.issue_type} onChange={(e) => setForm({ ...form, issue_type: e.target.value })}>
                  {ISSUE_TYPES.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Severity
                <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                  {["low", "medium", "high", "critical"].map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <label>
              Description
              <textarea rows={2} maxLength={2000} required value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </label>
            <div className="row">
              <button className="btn btn-secondary" type="submit" disabled={busy || !form.description.trim()}>
                Log issue
              </button>
              <button className="btn btn-secondary" type="button" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <div>
            <button className="btn btn-secondary no-print" type="button" onClick={() => setAdding(true)}>
              Log an issue
            </button>
          </div>
        )
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function Details({ shipment: s, active, refresh }: { shipment: Shipment; active: boolean; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const { error, busy, run } = useAction(refresh);
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({
    transporter_name: s.transporter_name,
    lr_number: s.lr_number ?? "",
    vehicle_number: s.vehicle_number ?? "",
    driver_phone: s.driver_phone ?? "",
    tracking_reference: s.tracking_reference ?? "",
    notes: s.notes ?? "",
  });
  if (editing) {
    const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
    return (
      <form
        className="card stack-sm"
        onSubmit={async (e) => {
          e.preventDefault();
          const body: Record<string, string | null> = {};
          for (const k of Object.keys(form) as (keyof typeof form)[]) body[k] = form[k].trim() || null;
          body.transporter_name = form.transporter_name.trim();
          if (await run(() => api(`/shipments/${s.id}`, { method: "PATCH", body, ifMatch: `"${s.version}"` }))) setEditing(false);
        }}
      >
        <h2 className="section">Details</h2>
        <label>
          Transporter
          <input value={form.transporter_name} maxLength={120} required onChange={set("transporter_name")} />
        </label>
        <label>
          LR / docket number
          <input value={form.lr_number} maxLength={60} onChange={set("lr_number")} />
        </label>
        <label>
          Vehicle number
          <input value={form.vehicle_number} maxLength={60} onChange={set("vehicle_number")} />
        </label>
        <label>
          Driver phone
          <input value={form.driver_phone} maxLength={20} onChange={set("driver_phone")} />
        </label>
        <label>
          Tracking reference
          <input value={form.tracking_reference} maxLength={60} onChange={set("tracking_reference")} />
        </label>
        <label>
          Notes
          <textarea rows={2} maxLength={1000} value={form.notes} onChange={set("notes")} />
        </label>
        <div className="row">
          <button className="btn btn-primary" type="submit" disabled={busy}>
            Save
          </button>
          <button className="btn btn-secondary" type="button" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </div>
        {error ? <ErrorNotice error={error} /> : null}
      </form>
    );
  }
  return (
    <section className="card">
      <h2 className="section">Details</h2>
      <dl className="kv">
        <dt>From</dt>
        <dd>{s.facility_name}</dd>
        <dt>Transporter</dt>
        <dd>
          {s.transporter_name} · {s.transport_mode}
        </dd>
        <dt>LR</dt>
        <dd>{s.lr_number ?? "—"}</dd>
        <dt>Vehicle</dt>
        <dd>{s.vehicle_number ?? "—"}</dd>
        <dt>Driver</dt>
        <dd>{s.driver_phone ?? "—"}</dd>
        <dt>Dispatched</dt>
        <dd>{s.dispatched_at ? formatDateTime(s.dispatched_at) : "—"}</dd>
        <dt>Expected</dt>
        <dd>{s.expected_delivery_at ? formatDateTime(s.expected_delivery_at) : "—"}</dd>
        <dt>Delivered</dt>
        <dd>{s.delivered_at ? formatDateTime(s.delivered_at) : "—"}</dd>
        <dt>Created</dt>
        <dd>
          {formatDateTime(s.created_at)} · {s.created_by?.full_name ?? "—"}
        </dd>
        {s.closed_at ? (
          <>
            <dt>Closed</dt>
            <dd>
              {formatDateTime(s.closed_at)} · {s.closed_by?.full_name ?? "—"}
              {s.close_note ? ` · ${s.close_note}` : ""}
            </dd>
          </>
        ) : null}
        {s.cancelled_at ? (
          <>
            <dt>Cancelled</dt>
            <dd>
              {formatDateTime(s.cancelled_at)} · {s.cancel_reason}
            </dd>
          </>
        ) : null}
      </dl>
      {s.notes ? <p style={{ whiteSpace: "pre-wrap" }}>{s.notes}</p> : null}
      {active && can("logistics.shipments.manage") ? (
        <button className="btn btn-secondary no-print" type="button" onClick={() => setEditing(true)}>
          Edit details
        </button>
      ) : null}
    </section>
  );
}

function CloseCard({ shipment: s, active, refresh }: { shipment: Shipment; active: boolean; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const { error, run } = useAction(refresh);
  if (!active || !can("logistics.shipments.manage")) return null;
  const needsNote = s.status === "delivered" && s.confirmation_status !== "confirmed";
  return (
    <section className="card stack-sm no-print">
      <h2 className="section">Close</h2>
      <p className="muted small">
        A delivered shipment closes once its POD is verified and every claim is closed. Closing without the customer&apos;s confirmation needs a note.
      </p>
      <div className="row">
        <ReasonButton
          label="Close shipment"
          required={needsNote}
          prompt={needsNote ? "The customer has not confirmed a complete delivery. Why close it anyway?" : "Note (optional)"}
          onConfirm={async (note) => {
            await run(() => api(`/shipments/${s.id}/close`, { method: "POST", body: note ? { note } : {}, ifMatch: `"${s.version}"` }));
          }}
        />
        <ReasonButton
          label="Cancel shipment"
          danger
          prompt="Why is this shipment cancelled? Use this only for a shipment registered by mistake."
          onConfirm={async (reason) => {
            await run(() => api(`/shipments/${s.id}/cancel`, { method: "POST", body: { reason }, ifMatch: `"${s.version}"` }));
          }}
        />
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function Notifications({ shipment: s, tick }: { shipment: Shipment; tick: number }) {
  const [items, setItems] = useState<Notification[]>([]);
  useEffect(() => {
    api<{ items: Notification[] }>(`/shipments/${s.id}/notifications`)
      .then(({ data }) => setItems(data.items))
      .catch(() => setItems([]));
  }, [s.id, tick]);
  if (items.length === 0) return null;
  return (
    <section className="card stack-sm">
      <h2 className="section">Messages</h2>
      <ol className="timeline">
        {items.map((n) => (
          <li key={n.id}>
            <strong>{n.event_type === "delivery_confirmation" ? "Confirmation link" : "Dispatch update"}</strong>{" "}
            <DBadge status={n.send_status} label={n.send_status} />
            <div className="muted small">
              {n.recipient_name ?? "—"} {n.recipient ? `· ${n.recipient}` : ""} · {formatDateTime(n.created_at)}
              {n.provider ? ` · ${n.provider}` : ""}
            </div>
            {n.failure_reason ? <div className="small">{n.failure_reason}</div> : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
