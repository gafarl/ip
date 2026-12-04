"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { OrderDispatches } from "@/components/OrderDispatches";
import { ApprovalBox, DocumentEditor, LinesTable, ReasonButton, StatusBadge } from "@/components/Sales";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { ORDER_STATUS_LABELS, formatDate, type OrderStatus, type SalesOrder, type StatusChange } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; order: SalesOrder };

export default function OrderPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("sales.orders.read");
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<SalesOrder>(`/sales-orders/${id}`);
      setLoad({ status: "ok", order: data });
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

  if (!canRead) return <NoAccess what="sales orders" />;
  if (load.status === "loading") return <Loading />;
  if (load.status === "error") {
    return load.error.status === 404 ? (
      <div className="notice notice-warn" role="alert">
        <strong>Order not found.</strong>
        <p>
          It may not exist, or it belongs to a customer outside your scope. <Link href="/sales/orders">Back to orders</Link>
        </p>
      </div>
    ) : (
      <ErrorNotice error={load.error} onRetry={() => void refresh()} />
    );
  }
  return <OrderView key={load.order.version} order={load.order} onChange={(order) => setLoad({ status: "ok", order })} refresh={refresh} />;
}

const CANCELLABLE: OrderStatus[] = ["draft", "pending_approval", "confirmed", "on_hold"];

function OrderView({ order: o, onChange, refresh }: { order: SalesOrder; onChange: (o: SalesOrder) => void; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const canManage = can("sales.orders.manage");
  const canAmend = can("sales.orders.amend");
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [historyKey, setHistoryKey] = useState(0);

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setError(null);
    try {
      const { data } = await api<SalesOrder>(`/sales-orders/${o.id}/${path}`, { method: "POST", body, ifMatch: `"${o.version}"` });
      onChange(data);
      setHistoryKey((k) => k + 1);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
      if (err.status === 412) await refresh();
    } finally {
      setBusy(false);
    }
  }

  const live = ["draft", "pending_approval", "confirmed", "on_hold"].includes(o.status);
  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/sales/orders">Sales orders</Link>
          </p>
          <h1>{o.order_number}</h1>
          <p className="muted">
            <Link href={`/crm/customers/${o.organisation_id}`}>{o.organisation_name}</Link> ·{" "}
            <StatusBadge status={o.status} label={ORDER_STATUS_LABELS[o.status]} />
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
            {editing ? (
              <DocumentEditor
                kind="order"
                customer={null}
                existing={o}
                onSaved={(doc) => {
                  setEditing(false);
                  onChange(doc as SalesOrder);
                }}
                onCancel={() => setEditing(false)}
              />
            ) : (
              <LinesTable items={o.items} subtotal={o.subtotal} taxTotal={o.tax_total} total={o.total} linesWithoutTax={o.lines_without_tax_rate}
                showReasons={(o.status === "draft" && o.needs_approval) || o.status === "pending_approval"}
              />
            )}
          </section>
          {["confirmed", "partially_fulfilled", "fulfilled", "on_hold"].includes(o.status) ? <OrderDispatches orderId={o.id} refreshKey={historyKey} /> : null}
          <History orderId={o.id} refreshKey={historyKey} />
        </div>
        <div className="stack">
          {live || o.approval ? (
            <ApprovalBox approval={o.approval} needsApproval={o.status === "draft" && o.needs_approval} reasons={o.approval_reasons} />
          ) : null}
          {canManage ? (
            <section className="card no-print">
              <h2 className="section">Next step</h2>
              <div className="row">
                {o.status === "draft" && !editing ? (
                  <>
                    <button className="btn btn-primary" disabled={busy} onClick={() => void act("confirm")}>
                      {o.needs_approval ? "Submit for approval" : "Confirm order"}
                    </button>
                    <button className="btn btn-secondary" onClick={() => setEditing(true)}>
                      Edit
                    </button>
                  </>
                ) : null}
                {["confirmed", "partially_fulfilled"].includes(o.status) ? <ReasonButton label="Put on hold" prompt="Why is the order on hold?" onConfirm={(reason) => act("hold", { reason })} /> : null}
                {o.status === "on_hold" ? (
                  <button className="btn btn-primary" disabled={busy} onClick={() => void act("release")}>
                    Release hold
                  </button>
                ) : null}
                {["confirmed", "on_hold"].includes(o.status) && canAmend ? (
                  <ReasonButton label="Amend" prompt="What needs changing? The order returns to draft and must be confirmed again." onConfirm={(reason) => act("amend", { reason })} />
                ) : null}
                {CANCELLABLE.includes(o.status) ? (
                  <ReasonButton label="Cancel order" prompt="Why is the order being cancelled?" danger onConfirm={(reason) => act("cancel", { reason })} />
                ) : null}
              </div>
              {["confirmed", "on_hold"].includes(o.status) ? <AfterConfirmation order={o} onChange={onChange} /> : null}
              {error ? <ErrorNotice error={error} /> : null}
            </section>
          ) : null}
          <section className="card">
            <h2 className="section">Details</h2>
            <dl className="kv">
              <dt>Order date</dt>
              <dd>{formatDate(o.order_date)}</dd>
              <dt>Requested delivery</dt>
              <dd>{formatDate(o.requested_delivery_date)}</dd>
              <dt>Customer PO</dt>
              <dd>{o.customer_po_number ?? "—"}</dd>
              <dt>Payment terms</dt>
              <dd>{o.payment_terms ?? "—"}</dd>
              <dt>Freight terms</dt>
              <dd>{o.freight_terms ?? "—"}</dd>
              {o.quotation_id ? (
                <>
                  <dt>From quotation</dt>
                  <dd>
                    <Link href={`/sales/quotations/${o.quotation_id}`}>{o.quotation_number}</Link>
                  </dd>
                </>
              ) : null}
              <dt>Created</dt>
              <dd>
                {formatDateTime(o.created_at)} · {o.created_by?.full_name ?? "—"}
              </dd>
            </dl>
            {o.internal_notes ? (
              <>
                <h3 className="small muted">Internal notes</h3>
                <p style={{ whiteSpace: "pre-wrap" }}>{o.internal_notes}</p>
              </>
            ) : null}
          </section>
        </div>
      </div>
    </>
  );
}

/** After confirmation only the delivery date and internal notes may change without an amendment. */
function AfterConfirmation({ order, onChange }: { order: SalesOrder; onChange: (o: SalesOrder) => void }) {
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState(order.requested_delivery_date ?? "");
  const [notes, setNotes] = useState(order.internal_notes ?? "");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  if (!open) {
    return (
      <p className="small">
        <button type="button" className="btn btn-link" onClick={() => setOpen(true)}>
          Change delivery date or internal notes
        </button>
      </p>
    );
  }
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          const { data } = await api<SalesOrder>(`/sales-orders/${order.id}`, {
            method: "PATCH",
            body: { requested_delivery_date: date || null, internal_notes: notes.trim() || null },
            ifMatch: `"${order.version}"`,
          });
          onChange(data);
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
          setBusy(false);
        }
      }}
    >
      <label>
        Requested delivery date
        <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </label>
      <label>
        Internal notes
        <textarea rows={3} maxLength={4000} value={notes} onChange={(e) => setNotes(e.target.value)} />
      </label>
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={() => setOpen(false)}>
          Back
        </button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </form>
  );
}

function History({ orderId, refreshKey }: { orderId: string; refreshKey: number }) {
  const [items, setItems] = useState<StatusChange[] | null>(null);
  useEffect(() => {
    api<{ items: StatusChange[] }>(`/sales-orders/${orderId}/status-history`)
      .then(({ data }) => setItems(data.items))
      .catch(() => setItems([]));
  }, [orderId, refreshKey]);
  const label = (s?: string) => (s ? (ORDER_STATUS_LABELS[s as OrderStatus] ?? s) : "—");
  return (
    <section className="card">
      <h2 className="section">Status history</h2>
      {items === null ? <Loading /> : null}
      {items?.length === 0 ? <p className="muted small">No changes yet.</p> : null}
      <ol className="timeline">
        {items?.map((h, i) => (
          <li key={`${h.changed_at}-${i}`}>
            <strong>
              {h.old_status ? `${label(h.old_status)} → ` : ""}
              {label(h.new_status)}
            </strong>
            <div className="muted small">
              {formatDateTime(h.changed_at)} · {h.changed_by?.full_name ?? "—"}
              {h.reason ? ` · ${h.reason}` : ""}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
