"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { DBadge, ShipmentForm } from "@/components/Delivery";
import { Badge } from "@/components/Inventory";
import { ReasonButton } from "@/components/Sales";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { TRANSPORT_LABELS } from "@/lib/delivery";
import { DISPATCH_STATUS_LABELS, RESERVATION_LABELS, formatQty, nextDispatchSteps, type Dispatch, type DispatchStep } from "@/lib/inventory";
import { formatDate, type StatusChange } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; dispatch: Dispatch };

const STEP_LABELS: Record<DispatchStep, string> = {
  picking: "Start picking",
  packed: "Mark packed",
  ready: "Mark ready",
  dispatched: "Mark dispatched",
};

export default function DispatchPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("logistics.dispatches.read");
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<Dispatch>(`/dispatches/${id}`);
      setLoad({ status: "ok", dispatch: data });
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

  if (!canRead) return <NoAccess what="dispatches" />;
  if (load.status === "loading") return <Loading />;
  if (load.status === "error") {
    return load.error.status === 404 ? (
      <div className="notice notice-warn" role="alert">
        <strong>Dispatch not found.</strong>
        <p>
          It may not exist, or it is outside your facilities. <Link href="/logistics/dispatches">Back to dispatches</Link>
        </p>
      </div>
    ) : (
      <ErrorNotice error={load.error} onRetry={() => void refresh()} />
    );
  }
  return <DispatchView key={load.dispatch.version} dispatch={load.dispatch} onChange={(dispatch) => setLoad({ status: "ok", dispatch })} refresh={refresh} />;
}

function DispatchView({ dispatch: d, onChange, refresh }: { dispatch: Dispatch; onChange: (d: Dispatch) => void; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const canManage = can("logistics.dispatches.manage");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [historyKey, setHistoryKey] = useState(0);
  const open = !["dispatched", "cancelled"].includes(d.status);

  async function act(path: string, body: unknown, method: "POST" | "PATCH" = "POST") {
    setBusy(true);
    setError(null);
    try {
      const { data } = await api<Dispatch>(`/dispatches/${d.id}${path}`, { method, body, ifMatch: `"${d.version}"` });
      onChange(data);
      setHistoryKey((k) => k + 1);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
      if (err.status === 412) await refresh();
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  }

  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/logistics/dispatches">Dispatches</Link>
          </p>
          <h1>{d.dispatch_number}</h1>
          <p className="muted">
            <Link href={`/sales/orders/${d.order_id}`}>{d.order_number}</Link> · {d.organisation_name} · <Badge status={d.status} label={DISPATCH_STATUS_LABELS[d.status]} />
          </p>
        </div>
        <button type="button" className="btn btn-secondary no-print" onClick={() => window.print()}>
          Print
        </button>
      </div>
      <div className="split">
        <div className="stack">
          <section className="card">
            <h2 className="section">Lines</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Item</th>
                    <th>Batch</th>
                    <th style={{ textAlign: "right" }}>Quantity</th>
                    <th>Stock</th>
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((i) => (
                    <tr key={i.id}>
                      <td>{i.line_no}</td>
                      <td>
                        <strong>{i.sku}</strong>
                        <div className="muted small">{i.description}</div>
                      </td>
                      <td>{i.batch_number ?? <span className="muted">—</span>}</td>
                      <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(i.quantity)}</td>
                      <td>{i.reservation_status ? <Badge status={i.reservation_status} label={RESERVATION_LABELS[i.reservation_status] ?? i.reservation_status} /> : null}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <History dispatchId={d.id} refreshKey={historyKey} />
        </div>
        <div className="stack">
          {canManage && open ? (
            <section className="card no-print stack-sm">
              <h2 className="section">Next step</h2>
              {confirming ? (
                <div className="notice notice-warn">
                  <strong>Mark {d.dispatch_number} as dispatched?</strong>
                  <p>This issues the stock from {d.facility_name} and updates the order. It cannot be undone here; returns come back as a receipt.</p>
                  <div className="row">
                    <button className="btn btn-primary" type="button" disabled={busy} onClick={() => void act("/status", { status: "dispatched" })}>
                      {busy ? "Posting…" : "Yes, dispatched"}
                    </button>
                    <button className="btn btn-secondary" type="button" onClick={() => setConfirming(false)}>
                      Back
                    </button>
                  </div>
                </div>
              ) : (
                <div className="row">
                  {nextDispatchSteps(d.status).map((step) => (
                    <button
                      key={step}
                      type="button"
                      className={`btn ${step === "dispatched" ? "btn-primary" : "btn-secondary"}`}
                      disabled={busy}
                      onClick={() => (step === "dispatched" ? setConfirming(true) : void act("/status", { status: step }))}
                    >
                      {STEP_LABELS[step]}
                    </button>
                  ))}
                  <ReasonButton label="Cancel dispatch" danger prompt="Why is this dispatch cancelled? Reserved stock is released." onConfirm={(reason) => act("/cancel", { reason })} />
                </div>
              )}
              {error ? <ErrorNotice error={error} /> : null}
            </section>
          ) : null}
          {!open && error ? <ErrorNotice error={error} /> : null}
          <ShipmentCard dispatch={d} />
          <Details dispatch={d} canEdit={canManage && d.status !== "cancelled"} onSave={(body) => act("", body, "PATCH")} />
        </div>
      </div>
    </>
  );
}

function Details({ dispatch: d, canEdit, onSave }: { dispatch: Dispatch; canEdit: boolean; onSave: (body: Record<string, string | null>) => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({
    dispatch_date: d.dispatch_date ?? "",
    invoice_reference: d.invoice_reference ?? "",
    eway_bill_number: d.eway_bill_number ?? "",
    notes: d.notes ?? "",
  });
  const dateEditable = d.status !== "dispatched";

  if (editing) {
    return (
      <form
        className="card stack-sm"
        onSubmit={async (e) => {
          e.preventDefault();
          const body: Record<string, string | null> = {
            invoice_reference: form.invoice_reference.trim() || null,
            eway_bill_number: form.eway_bill_number.trim() || null,
            notes: form.notes.trim() || null,
          };
          if (dateEditable) body.dispatch_date = form.dispatch_date || null;
          await onSave(body);
          setEditing(false);
        }}
      >
        <h2 className="section">Details</h2>
        {dateEditable ? (
          <label>
            Dispatch date
            <input type="date" value={form.dispatch_date} onChange={(e) => setForm({ ...form, dispatch_date: e.target.value })} />
          </label>
        ) : null}
        <label>
          Tally invoice reference
          <input value={form.invoice_reference} maxLength={60} onChange={(e) => setForm({ ...form, invoice_reference: e.target.value })} />
        </label>
        <label>
          E-way bill number
          <input value={form.eway_bill_number} maxLength={60} onChange={(e) => setForm({ ...form, eway_bill_number: e.target.value })} />
        </label>
        <label>
          Notes
          <textarea rows={2} maxLength={1000} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
        </label>
        <div className="row">
          <button className="btn btn-primary" type="submit">
            Save
          </button>
          <button className="btn btn-secondary" type="button" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </div>
      </form>
    );
  }
  return (
    <section className="card">
      <h2 className="section">Details</h2>
      <dl className="kv">
        <dt>From</dt>
        <dd>{d.facility_name}</dd>
        <dt>Dispatch date</dt>
        <dd>{formatDate(d.dispatch_date)}</dd>
        <dt>Tally invoice</dt>
        <dd>{d.invoice_reference ?? "—"}</dd>
        <dt>E-way bill</dt>
        <dd>{d.eway_bill_number ?? "—"}</dd>
        {d.dispatched_at ? (
          <>
            <dt>Dispatched</dt>
            <dd>
              {formatDateTime(d.dispatched_at)} · {d.dispatched_by?.full_name ?? "—"}
            </dd>
          </>
        ) : null}
        {d.cancelled_at ? (
          <>
            <dt>Cancelled</dt>
            <dd>
              {formatDateTime(d.cancelled_at)} · {d.cancel_reason}
            </dd>
          </>
        ) : null}
        <dt>Created</dt>
        <dd>
          {formatDateTime(d.created_at)} · {d.created_by?.full_name ?? "—"}
        </dd>
      </dl>
      {d.notes ? <p style={{ whiteSpace: "pre-wrap" }}>{d.notes}</p> : null}
      {canEdit ? (
        <button className="btn btn-secondary no-print" type="button" onClick={() => setEditing(true)}>
          Edit details
        </button>
      ) : null}
    </section>
  );
}

function ShipmentCard({ dispatch: d }: { dispatch: Dispatch }) {
  const { can } = useSession();
  const router = useRouter();
  if (d.status !== "dispatched") return null;
  return (
    <section className="card stack-sm no-print">
      <h2 className="section">Shipment</h2>
      {d.shipment_id ? (
        <p>
          {can("logistics.shipments.read") ? <Link href={`/logistics/shipments/${d.shipment_id}`}>{d.shipment_number}</Link> : d.shipment_number}{" "}
          {d.shipment_status ? <DBadge status={d.shipment_status} label={TRANSPORT_LABELS[d.shipment_status]} /> : null}
        </p>
      ) : can("logistics.shipments.manage") ? (
        <>
          <p className="muted small">Record the transporter and LR so the goods can be tracked and the customer asked to confirm delivery.</p>
          <ShipmentForm dispatchId={d.id} onCreated={(s) => router.push(`/logistics/shipments/${s.id}`)} />
        </>
      ) : (
        <p className="muted">No shipment registered yet.</p>
      )}
    </section>
  );
}

function History({ dispatchId, refreshKey }: { dispatchId: string; refreshKey: number }) {
  const [items, setItems] = useState<StatusChange[] | null>(null);
  useEffect(() => {
    api<{ items: StatusChange[] }>(`/dispatches/${dispatchId}/status-history`)
      .then(({ data }) => setItems(data.items))
      .catch(() => setItems([]));
  }, [dispatchId, refreshKey]);
  if (!items || items.length === 0) return null;
  return (
    <section className="card">
      <h2 className="section">History</h2>
      <ol className="timeline">
        {items.map((h, i) => (
          <li key={i}>
            <strong>{DISPATCH_STATUS_LABELS[h.new_status as keyof typeof DISPATCH_STATUS_LABELS] ?? h.new_status}</strong>
            <span className="muted small">
              {" "}
              · {formatDateTime(h.changed_at)} · {h.changed_by?.full_name ?? "—"}
            </span>
            {h.reason ? <div className="small">{h.reason}</div> : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
